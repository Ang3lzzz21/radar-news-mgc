import asyncio
import http.server
import io
import json
import threading
import time
import types
import urllib.error
from concurrent.futures import ThreadPoolExecutor

import pytest

import copieur as c
import lancements

W, X, M = "W" * 44, "X" * 44, "M" * 44
F = f"{M}:{W}"  # la copie fictive de l'achat de M par W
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
    assert c.analyser_tx(tx(-1, 0, 500, err={"x": 1}), W) is None
    assert c.analyser_tx(tx(-1, 0, 500), X) is None
    assert c.analyser_tx(tx(-1, 500, 400, extra=[(X, 9, 0)]), W) is None  # dépôt dans un pool
    pari = tx(**ACHAT)
    pari["transaction"]["message"]["accountKeys"].append({"pubkey": c.PARIS, "signer": False})
    assert c.analyser_tx(pari, W) is None


def test_ordre_automatique():
    """« Vends s'il double » : fomo vend et signe pour lui. Mais un tiers peut aussi lui envoyer des tokens."""
    v = c.analyser_tx(tx(0, 10**6, 0, signer=False, extra=[(USDC, 0, 5_247_184)]), W)
    assert (v["sens"], v["mint"], v["montant"], v["part"]) == ("vente", M, "5 $", 1.0)
    ailleurs = tx(0, 500, 250, extra=[(USDC, 0, 6_000_000)])        # seuls ses comptes de tokens sont cités
    ailleurs["transaction"]["message"]["accountKeys"] = [{"pubkey": "fomo", "signer": True}]
    assert c.analyser_tx(ailleurs, W)["part"] == 0.5
    achat = dict(avant=0, apres=10**6, signer=False)
    assert c.analyser_tx(tx(**achat, extra=[(USDC, 50_000_000, 0)]), W)["sens"] == "achat"
    assert c.analyser_tx(tx(**achat), W) is None                    # offert : il n'a rien payé
    assert c.analyser_tx(tx(**achat, extra=[(USDC, 50_000_000, 0), (X, 0, 480)]), W) is None  # un piège ?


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
    assert c.refus_token(BON, 60) == ""
    assert c.refus_token({}, 60)
    assert c.refus_token({**BON, "liquidity": 100}, 60)
    assert c.refus_token({**BON, "mcap": 99_000}, 60) == ""
    assert c.refus_token({**BON, "mcap": 250_000}, 60) == "coin déjà trop gros (250 000 $)"
    for k, valeur in [("mintAuthorityDisabled", None), ("freezeAuthorityDisabled", False),
                      ("isSus", True), ("topHoldersPercentage", 80),
                      ("topHoldersPercentage", None), ("devBalancePercentage", 46)]:
        assert c.refus_token({**BON, "audit": {**BON["audit"], k: valeur}}, 60), k
        # Les traders étudiés sur des coins tout neufs : seule la répartition des tokens est acceptée.
        assert bool(c.refus_token({**BON, "audit": {**BON["audit"], k: valeur}}, 60, souple=True)) == (
            k not in ("topHoldersPercentage", "devBalancePercentage")), k
    # Un coin qui vient de naître contient l'équivalent de 30 SOL : trop peu, quel que soit le prix du SOL.
    assert c.refus_token({**BON, "liquidity": 3000}, 60) == "" and c.refus_token({**BON, "liquidity": 2000}, 45) == ""
    assert c.refus_token({**BON, "liquidity": 3000}, 100) == "liquidité trop faible (3 000 $)"
    assert c.refus_token({**BON, "liquidity": 2000}, 60) and c.refus_token({**BON, "liquidity": 2000}, 60, souple=True)
    # Et tant que ces coins sont petits : au-delà de 200 SOL, les copier fait perdre. Les autres traders n'ont pas cette limite.
    jeune = {**BON, "circSupply": 1e9, "decimals": 6}
    assert c.refus_token(jeune, 60, True, 199e-15) == "" == c.refus_token(jeune, 60, False, 201e-15) == c.refus_token(BON, 60, True, 1)
    assert c.refus_token(jeune, 60, True, 201e-15) == "coin déjà monté (12 060 $)"


def test_trop_vite():
    def il_y_a(minutes):  # une date comme Jupiter les écrit
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 60 * minutes))
    vite = {**BON, "createdAt": il_y_a(8), "graduatedAt": il_y_a(3)}
    assert c.refus_token(vite, 60) == c.refus_token(vite, 60, souple=True) == (
        "monté trop vite : né il y a moins d'un quart d'heure, et déjà sur le grand marché")
    assert c.refus_token({**vite, "graduatedAt": None}, 60) == ""                 # encore sur sa plateforme de lancement
    assert c.refus_token({**vite, "createdAt": il_y_a(16)}, 60) == ""
    assert c.refus_token({**vite, "firstPool": {"createdAt": il_y_a(16)}}, 60) == ""        # échangé depuis plus longtemps
    assert c.refus_token({**vite, "createdAt": None, "firstPool": {"createdAt": il_y_a(8)}}, 60) != ""
    assert c.refus_token({**vite, "createdAt": "0001-01-01T00:00:00Z"}, 60) == ""                     # date inconnue
    assert c.refus_token({**vite, "createdAt": None}, 60) == c.refus_token({**vite, "createdAt": "hier"}, 60) == ""
    assert not c.trop_vite(vite, time.time() - 240)                         # à ce moment-là, il n'y était pas encore


def test_lire_positions():
    def t(heure, sens, mint, quantite, dollars):
        return dict(heure=heure, sens=sens, mint=mint, quantite=quantite, dollars=dollars, repere={"prix": None, "n": heure})
    a, b = c.lire_positions([  # dans le désordre : on lit du plus récent au plus ancien
        t(150, "achat", X, 10, 100), t(140, "vente", X, 5, 50), t(130, "vente", M, 150, 300),
        t(120, "vente", M, 50, 100), t(110, "achat", M, 100, 100), t(100, "achat", M, 100, 100)])
    assert (a["mint"], a["debut"], a["prix"], a["fin"], a["mise"]) == (M, 100, 1.0, 130, 100)  # sa mise : le premier achat, seul copié
    assert a["ventes"] == [(120, 0.25, 2.0), (130, 1.0, 2.0)] and (a["achat"]["n"], a["vente"]["n"]) == (100, 130)
    assert (b["mint"], b["fin"], b["ventes"], b["achat"]["n"]) == (X, None, [], 150)


def test_ses_frais_a_lui():
    """Ce que le coin a fait sur le marché, sans les frais du trader : les nôtres sont déjà comptés à part."""
    def rapport(vente, monnaie=WSOL, achat=(WSOL, 1000, 1010, 0)):  # payé 101,50 $, revendu 197,40 $
        p, = c.lire_positions([dict(heure=1, sens="achat", mint=M, quantite=1, dollars=101.5, repere={"prix": achat}),
                               dict(heure=2, sens="vente", mint=M, quantite=1, dollars=197.4, repere={"prix": vente and (
                                   monnaie, vente, vente, 0)})])
        return p["ventes"][0][2] / p["prix"]
    assert rapport(2000) == pytest.approx(2)            # son portefeuille, lui, dit x1,94
    for inconnu in (rapport(None), rapport(2000, achat=None), rapport(2000, USDC), rapport(5000)):
        assert inconnu == pytest.approx(197.4 / 101.5)  # prix manquant, autre monnaie, ou plusieurs marchés


def test_gain_copie():
    frais = 0.97 / 1.03
    p = {"prix": 2.0, "ventes": [(1, 0.5, 4.0), (2, 1.0, 2.0)], "fin": 2}  # moitié à x2, le reste à x1
    assert c.gain_copie(p, 0, 0, 0) == pytest.approx(1.5 * frais - 1)
    assert c.gain_copie(p, 0, 0.1, 0.2) == pytest.approx(1.5 * 0.8 / 1.1 * frais - 1)
    p["ventes"], p["fin"] = [(1, 0.5, 4.0)], None                          # le reste n'est pas vendu
    assert c.gain_copie(p, 6.0, 0, 0) == pytest.approx((1 + 0.5 * 3) * frais - 1)
    assert c.gain_copie(p, 0, 0, 0) == pytest.approx(1 * frais - 1)
    # Comme le bot : tout est vendu dès que la copie vaut trois fois sa mise, même si le trader attend plus haut.
    assert c.gain_copie({"prix": 1e-9, "ventes": [(1, 1.0, 5.0)], "fin": 1}) == 2
    assert c.gain_copie(p, 50.0, 0, 0) == pytest.approx(0.5 * 2 * frais + 0.5 * 3 - 1)
    p["ventes"], p["fin"] = [(1, 0.5, 4.0), (2, 0.5, 20.0), (3, 1.0, 1.0)], 3
    assert c.gain_copie(p, 0, 0, 0) == pytest.approx(0.5 * 2 * frais + 0.5 * 3 - 1)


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
    monkeypatch.setattr(c, "demander", lambda req, delai: urlopen(req, delai).read())
    monkeypatch.setattr(c, "REFUS", {})
    pauses = []
    monkeypatch.setattr(c.time, "sleep", pauses.append)
    assert c.coter(WSOL, M, 1) == 7 and pauses == [0.5, 1]
    for _ in range(2):
        with pytest.raises(c.SansRoute):
            c.coter(WSOL, M, 1)
    with pytest.raises(c.ErreurApi) as e:
        c.coter(WSOL, M, 1)
    assert not isinstance(e.value, c.SansRoute)
    reponses, pauses[:] = [(429, b"lent")] * 3, []
    with pytest.raises(c.ErreurApi, match="code 429"):  # la recherche, elle, n'est pas pressée
        c.rpc("getTransaction", "S", delai=60, patience=(10, 20))
    assert pauses == [10, 20] and not reponses


def test_question_rare(monkeypatch):
    """Insister prolongerait le refus de Solana : on attend dix secondes, et seulement pour cette question-là."""
    posees, heure = [], [1000.0]

    def demander(req, delai):
        posees.append((json.loads(req.data)["method"], heure[0]))
        if heure[0] < 1005:
            raise urllib.error.HTTPError(req.full_url, 429, "x", {}, io.BytesIO(b"trop"))
        return b'{"result": 7}'
    monkeypatch.setattr(c, "demander", demander)
    monkeypatch.setattr(c, "REFUS", {})
    monkeypatch.setattr(c.time, "time", lambda: heure[0])
    monkeypatch.setattr(c.time, "sleep", lambda s: heure.__setitem__(0, heure[0] + s))
    with pytest.raises(c.ErreurApi, match="code 429"):
        c.rpc("getSignaturesForAddress", W)
    assert posees == [("getSignaturesForAddress", 1000)] and heure == [1003.5]
    with pytest.raises(c.ErreurApi, match="^getSignaturesForAddress : code 429"):  # et non « Solana… » : un non définitif
        c.rpc("getSignaturesForAddress", W, patience=())
    assert c.rpc("getMultipleAccounts", [W]) == 7           # celle-là, il l'accepte cinquante fois : on insiste
    assert [m for m, _ in posees[1:]] == ["getMultipleAccounts"] * 3
    assert c.rpc("getSignaturesForAddress", W, patience=(10, 10)) == 7 and posees[-1][1] == heure[0] == 1013.5 + 1.5


def test_trades_du_bloc(monkeypatch):
    """Un trade lu dans son bloc dit la même chose que lu seul. Solana refuse de le montrer seul : on le lit dans son bloc."""
    def transaction(signature, t, *comptes):
        cles = t["transaction"]["message"]["accountKeys"] + [{"pubkey": k, "signer": False} for k in comptes]
        return {"meta": t["meta"], "transaction": {"accountKeys": cles, "signatures": [signature, "seconde"]}, "version": 0}
    achat, autre = tx(**ACHAT), json.loads(json.dumps(tx(**ACHAT)).replace(W, "autre"))
    reponse = {"jsonrpc": "2.0", "id": 1, "result": {"blockTime": 7, "parentSlot": 4, "transactions": [
        transaction("a1", autre, "tiers"), transaction("b2", achat), transaction("c3", autre, W + "x")]}}
    demandes, refusees, heure = [], ["getTransaction"], [1000.0]

    def demander(req, delai):
        demandes.append(json.loads(req.data)["method"])
        if demandes[-1] in refusees:
            raise urllib.error.HTTPError(req.full_url, 429, "x", {}, io.BytesIO(b"trop"))
        if demandes[-1] == "getTransaction":
            return b'{"result": {"lue": "seule"}}'
        return json.dumps(reponse, indent=indent).encode()
    monkeypatch.setattr(c, "demander", demander)
    monkeypatch.setattr(c.time, "time", lambda: heure[0])
    monkeypatch.setattr(c.time, "sleep", lambda s: heure.__setitem__(0, heure[0] + s))
    for indent in (None, 1):
        monkeypatch.setattr(c, "LUES", c.OrderedDict())
        monkeypatch.setattr(c, "REFUS", {})
        assert c.trades_du_bloc(5, W) == ["b2"] and c.trades_du_bloc(5, "personne") == [] and list(c.LUES) == ["b2"]
        assert c.analyser_tx(c.LUES["b2"], W) == c.analyser_tx(achat, W) and c.LUES["b2"]["blockTime"] == 7
        assert c.LUES["b2"]["slot"] == 5
        demandes.clear()
        assert c.lire_transaction("b2") == c.LUES["b2"] and not demandes
        assert c.lire_transaction("c3", 5) == c.LUES["c3"] and demandes == ["getTransaction", "getBlock"]
    reponse["result"]["transactions"] = [transaction(f"t{n}", achat) for n in range(120)]
    assert len(c.trades_du_bloc(5, W)) == 120 and len(c.LUES) == 100                 # le serveur a peu de mémoire

    # Solana refuse aussi le bloc : on ne le redemande pas avant dix secondes, et la transaction, de moins en moins souvent.
    refusees.append("getBlock")
    demandes.clear()
    with pytest.raises(c.ErreurApi, match="d4… non lue"):
        c.lire_transaction("d4", 5)
    assert demandes.count("getBlock") == 2 and demandes.count("getTransaction") < 9 and heure[0] < 1016
    refusees.clear()
    assert c.lire_transaction("d4", 5) == {"lue": "seule"}
    heure[0] += 10
    reponse = {"error": {"code": -32007, "message": "Slot 5 was skipped, or missing due to ledger jump"}}
    assert c.trades_du_bloc(5, W) == []
    reponse = {"error": {"code": -32004, "message": "Block not available for slot 5"}}
    with pytest.raises(c.ErreurApi, match="Block not available"):
        c.trades_du_bloc(5, W)


def test_connexion_gardee(monkeypatch):
    """Les questions à Solana passent par la même connexion. S'il l'a refermée sans le dire, on en prend une autre."""
    portes, ensemble = [], threading.Barrier(3)

    class Solana(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            question = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["method"]
            portes.append(self.client_address[1])
            if question == "à trois":
                ensemble.wait(5)
            if question == "lente":
                time.sleep(.3)
            texte = json.dumps({"result": question}).encode()
            self.send_response(429 if question == "de trop" else 200)
            if question == "la dernière":
                self.send_header("Connection", "close")
            self.send_header("Content-Length", str(len(texte)))
            self.end_headers()
            self.wfile.write(texte)
            self.close_connection = question in ("raccroche", "la dernière", "lente")

        def log_message(self, *a):
            pass

    def demander(*questions, **options):
        """Pose ces questions en même temps, et dit par combien de connexions neuves elles sont passées."""
        avant, n = set(portes), len(portes)
        with ThreadPoolExecutor(3) as fils:
            assert list(fils.map(lambda q: c.rpc(q, **options), questions)) == list(questions)
        return len(set(portes[n:]) - avant)

    serveur = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Solana)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    monkeypatch.setattr(c, "RPC_URL", "http://127.0.0.1:%d/v1?cle=x" % serveur.server_port)
    monkeypatch.setattr(c, "LIENS", c.deque())
    assert [demander("a"), demander("b"), demander("c")] == [1, 0, 0]
    assert demander("à trois", "à trois", "à trois") == 2 and len(c.LIENS) == 3
    assert [demander("raccroche"), demander("raccroche"), demander("raccroche")] == [0, 0, 0]
    time.sleep(.05)                                                 # les trois sont refermées, sans qu'on le sache
    assert [demander("a"), len(c.LIENS), demander("b")] == [1, 1, 0]
    assert [demander("la dernière"), len(c.LIENS), demander("a")] == [0, 0, 1]
    with pytest.raises(c.ErreurApi, match="127.0.0.1 : code 429 ") as e:
        c.rpc("de trop", patience=())
    assert "cle" not in str(e.value) and demander("a") == 0
    assert demander("à trois", "à trois", "à trois") == 2 and len(c.LIENS) == 3
    with pytest.raises(c.ErreurApi, match="TimeoutError"):
        c.rpc("lente", delai=.05)
    assert not c.LIENS and demander("a") == 1                       # la réponse en retard n'ira pas à une autre question
    c.LIENS[0].fin = 0
    assert [demander("a"), len(c.LIENS)] == [1, 1]                  # de temps en temps, on en change
    serveur.shutdown()
    serveur.server_close()
    c.LIENS.popleft().close()
    with pytest.raises(c.ErreurApi, match="ConnectionRefusedError"):
        c.rpc("a")


def test_connexion_par_un_relais(monkeypatch):
    monkeypatch.setenv("https_proxy", "http://relais:3128")
    monkeypatch.setenv("no_proxy", "direct.fr")
    lien = c.connecter("https://solana.fr/v1")
    assert (lien.host, lien.port, lien._tunnel_host, lien._tunnel_port) == ("relais", 3128, "solana.fr", 443)
    lien = c.connecter("https://direct.fr:8899/v1")
    assert (lien.host, lien.port, lien._tunnel_host) == ("direct.fr", 8899, None)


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

    async def dire(t, silence=False):
        b.messages.append(t)
        b.sonneries += not silence
        return b.telegram_marche
    b.telegram_marche, b.sonneries = True, 0
    monkeypatch.setattr(c, "coter", coter)
    monkeypatch.setattr(c, "infos_token", lambda m: BON)
    monkeypatch.setattr(c, "solde_token", lambda w, m: b.solde_trader)
    b.dire = dire
    return b


def jouer(b, monkeypatch, *txs):
    async def f():
        for n, t in enumerate(txs):
            monkeypatch.setattr(c, "lire_transaction", lambda s, bloc, t=t: t)
            await b.sur_signature(W, f"{time.time()}{n}")
        await asyncio.sleep(0)
    asyncio.run(f())


def surveiller(b):
    async def f():
        await b.surveiller_position(F)
        await asyncio.sleep(0)
    asyncio.run(f())


def test_achat_puis_ventes(bot, monkeypatch):
    jouer(bot, monkeypatch, tx(**ACHAT))
    assert bot.p.positions[F]["symbole"] == "XYZ"
    assert bot.p.e["solde"] == pytest.approx(10 - 0.101)
    assert "+1% par rapport au sien" in bot.messages[0] and "Comme &lt;Toto&gt;, qui a mis 1.00 SOL" in bot.messages[0]
    bot.prix = 2000.0
    jouer(bot, monkeypatch, tx(1, 500, 250), tx(1, 250, 0))
    assert not bot.p.positions and len(bot.messages) == 3 and not bot.sonneries  # rien de vrai : le téléphone se tait
    assert bot.p.e["solde"] > 10.08
    s = bot.p.e["traders"][W]
    assert s["gagnantes"] == 1 and s["carres"] == pytest.approx(s["parts"] ** 2) and s["parts"] == pytest.approx(.93, abs=.01)
    assert c.Portefeuille(bot.p.fichier).e == bot.p.e
    assert "&lt;Toto&gt; : +0.093 SOL (+9.30 $), copies gagnantes : 1 sur 1" in bot.bilan()
    assert "10.09 SOL (1009 $), soit +0.9%" in bot.bilan()
    assert "0.1 SOL (10 $)\n" in bot.messages[0] and ", soit +9" in bot.messages[1]
    assert "Vente fictive de XYZ</b> : +0.0" in bot.messages[2] and " $), soit +9" in bot.messages[2]


def test_bilan_par_periode(bot, monkeypatch, tmp_path):
    """Ce qui a été gagné ou perdu en vendant : sur 24 heures, 7 jours et 30 jours, le vrai argent à part."""
    def lignes(texte):
        return [ligne[2:] for ligne in texte.splitlines() if ligne.startswith("• ")]
    assert "24 heures" not in bot.bilan() and "Trader par trader" not in bot.bilan()  # encore rien vendu
    il_y_a = [time.time() - 86400 * j for j in (0.9, 1.1, 6.9, 7.1, 29.9, 30.1)]
    bot.p.e["ventes"] = [[t, 0.5 ** n, False] for n, t in enumerate(il_y_a)] + [[il_y_a[1], -3.0, True]]
    assert lignes(bot.p.bilan({})) == ["24 heures : +1.000 SOL", "7 jours : +1.750 SOL", "30 jours : +1.938 SOL"]
    assert lignes(bot.p.bilan({}, reel=True, sol=60)) == [
        "24 heures : aucune vente", "7 jours : -3.000 SOL (-180 $)", "30 jours : -3.000 SOL (-180 $)"]
    jouer(bot, monkeypatch, tx(**ACHAT))
    bot.prix = 500.0
    jouer(bot, monkeypatch, tx(1, 10**6, 5 * 10**5), tx(1, 5 * 10**5, 0))
    ventes, perte = bot.p.e["ventes"], bot.p.e["traders"][W]["gain"]
    assert len(ventes) == 8 and il_y_a[5] not in [v[0] for v in ventes]  # la plus vieille est oubliée
    assert sum(v[1] for v in ventes[-2:]) == pytest.approx(perte) and perte < -.04 and not ventes[-1][2]
    assert "Vente fictive" in bot.messages[-1] and "$), soit -5" in bot.messages[-1]

    # Un bot plus ancien ne notait que les totaux : ils comptent comme une vente faite maintenant.
    ancien = json.loads(json.dumps(bot.p.e))
    del ancien["ventes"]
    ancien["positions"] = {F: {"trader": W, "cout": .05, "mise": .1, "reel": False, "gain": .02}}  # à moitié vendu
    (tmp_path / "ancien.json").write_text(json.dumps(ancien))
    (_, gain, vrai), = c.Portefeuille(tmp_path / "ancien.json").e["ventes"]
    assert gain == pytest.approx(perte + .02) and vrai is False
    ancien["traders"], ancien["positions"] = {}, {}
    (tmp_path / "ancien.json").write_text(json.dumps(ancien))
    assert c.Portefeuille(tmp_path / "ancien.json").e["ventes"] == []


def test_dollars():
    assert [c.dollars(*x) for x in ((1, 0), (1, 60.4), (.1, 60.4), (.1, 60.4, "+"), (-.5, 60.4, "+"), (-1e-6, 60.4, "+"))] == [
        "", " (60 $)", " (6.04 $)", " (+6.04 $)", " (-30 $)", " (+0.00 $)"]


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
    bot.prix, bot.traders = 1000.0, set()
    refuse("")                                          # trader plus suivi
    assert not bot.messages
    bot.traders = {W}
    jouer(bot, monkeypatch, il_y_a(45))                 # il garde tout : on copie, même 45 minutes après
    assert F in bot.p.positions and "il y a 45 min" in bot.messages[0]


def test_mauvais_jour(bot, monkeypatch):
    """En argent fictif, dix pertes dans la journée n'arrêtent pas l'essai : la onzième copie compte aussi."""
    for _ in range(10):
        bot.prix = 1000.0
        jouer(bot, monkeypatch, tx(**ACHAT))
        bot.prix = 100.0
        jouer(bot, monkeypatch, tx(1, 10**6, 0))
    bot.prix = 1000.0
    jouer(bot, monkeypatch, tx(**ACHAT))
    assert F in bot.p.positions and bot.p.e["traders"][W]["copies"] == 10 and bot.p.e["traders"][W]["gain"] < -.8


def jouer_comme(b, monkeypatch, qui, t):
    """La même transaction, faite par un autre trader."""
    monkeypatch.setattr(c, "lire_transaction", lambda s, bloc: json.loads(json.dumps(t).replace(W, qui)))

    async def f():
        await b.sur_signature(qui, f"{time.time()}{qui}")
        await asyncio.sleep(0)
    asyncio.run(f())


def test_chacun_son_essai(bot, monkeypatch, capsys):
    """Deux traders achètent le même coin : une copie pour chacun, vendue quand lui vend, comptée dans son essai à lui."""
    bot.traders = {W, X}
    jouer(bot, monkeypatch, tx(**ACHAT))
    bot.prix = 1100.0
    jouer_comme(bot, monkeypatch, X, tx(-1.1, 0, 10**6))
    p = bot.p.positions
    assert {cle: q["trader"] for cle, q in p.items()} == {F: W, f"{M}:{X}": X} and p[F]["quantite"] > p[f"{M}:{X}"]["quantite"]
    assert "Copies en cours : 2" in bot.bilan() and "Achat ignoré" not in capsys.readouterr().out
    bot.prix = 2000.0
    jouer(bot, monkeypatch, tx(1, 10**6, 0))            # le premier vend tout : la copie de l'autre ne bouge pas
    assert list(p) == [f"{M}:{X}"] and p[f"{M}:{X}"]["gardes"] == {X: 1} and "Acheté comme &lt;Toto&gt;." in bot.messages[-1]
    bot.prix = 500.0
    jouer_comme(bot, monkeypatch, X, tx(.5, 10**6, 0))
    traders = bot.p.e["traders"]
    assert not p and [traders[w]["copies"] for w in (W, X)] == [1, 1] and traders[W]["gain"] > 0 > traders[X]["gain"]
    assert f"Acheté comme {c.court(X)}. Raison : le trader vend." in bot.messages[-1]


def test_une_personne_deux_wallets(bot, monkeypatch, capsys):
    """Une seule copie par coin, grâce au premier de ses wallets qui l'achète. On garde tant que l'un des deux garde."""
    toto, p = bot.p.e["selection"]["traders"][0], bot.p.positions
    toto["aussi"] = [X]
    assert bot.wallets() == {W, X} and bot.p.nom(X) == "<Toto>" and "(2 wallets) : " in bot.ligne(W)
    jouer(bot, monkeypatch, tx(**ACHAT))
    jouer_comme(bot, monkeypatch, X, tx(**ACHAT))
    assert list(p) == [F] and p[F]["gardes"] == {W: 1, X: 1} and len(bot.messages) == 1
    assert "Achat ignoré" not in capsys.readouterr().out
    depart, bot.prix = p[F]["quantite"], 2000.0
    jouer(bot, monkeypatch, tx(1, 10**6, 0))            # le premier a tout vendu, mais le second garde tout
    surveiller(bot)
    assert p[F]["quantite"] == depart and len(bot.messages) == 1 and p[F]["gardes"] == {W: 0, X: 1}
    jouer_comme(bot, monkeypatch, X, tx(1, 10**6, 6 * 10**5))
    assert p[F]["quantite"] == pytest.approx(.6 * depart, abs=1) and p[F]["gardes"] == {W: 0, X: 1}
    jouer(bot, monkeypatch, tx(-1.1, 0, 10**6))         # le premier en rachète : on ne le suit plus sur ce coin
    jouer_comme(bot, monkeypatch, X, tx(1, 6 * 10**5, 0))
    assert not p and "Acheté comme &lt;Toto&gt;. Raison : le trader vend." in bot.messages[-1]
    assert list(bot.p.e["traders"]) == [W] and bot.p.copies(X) == bot.p.copies(W) and bot.p.copies(X)[0] == 1

    bot.prix = 1000.0
    jouer_comme(bot, monkeypatch, X, tx(**ACHAT))       # vendu, puis acheté par le second : c'est trop tard
    assert not p and "déjà copié, avec un autre de ses wallets" in capsys.readouterr().out
    jouer(bot, monkeypatch, tx(**ACHAT))                # le premier, lui, repart de zéro
    assert list(p) == [F]
    bot.p.vendre(F, p[F]["quantite"], 0)

    jouer_comme(bot, monkeypatch, X, autre := tx(**ACHAT, mint=(n := "N" * 44)))  # le second achète avant le premier
    assert p[f"{n}:{X}"]["gardes"] == {X: 1}
    jouer(bot, monkeypatch, tx(1, 10**6, 0, mint=n))    # le premier n'en avait pas acheté : cette vente ne dit rien
    assert p[f"{n}:{X}"]["gardes"] == {X: 1}
    jouer(bot, monkeypatch, autre)
    toto["aussi"].append(M)
    p[f"{n}:{X}"]["ouvert"] -= c.RAPIDE + 1
    jouer_comme(bot, monkeypatch, M, autre)             # un troisième arrive bien plus tard : à la vente, il ne compte pas
    assert list(p) == [f"{n}:{X}"] and p[f"{n}:{X}"]["gardes"] == {W: 1, X: 1}
    p[f"{n}:{X}"]["ouvert"] += c.RAPIDE + 1
    bot.prix = None                                     # invendable pour l'instant
    jouer(bot, monkeypatch, tx(1, 10**6, 0, mint=n))
    jouer_comme(bot, monkeypatch, X, tx(1, 10**6, 0, mint=n))
    jouer_comme(bot, monkeypatch, M, autre)             # un achat de plus n'annule pas une vente décidée
    bot.prix = 1000.0

    async def f():
        await bot.surveiller_position(f"{n}:{X}")
    asyncio.run(f())
    assert not p and bot.p.copies(M)[0] == 3 and set(bot.p.e["traders"]) == {W}


def test_deux_wallets_ventes_manquees(bot, monkeypatch):
    """Dernier filet : on ne vend que si aucun de ses wallets n'a plus le coin."""
    bot.p.e["selection"]["traders"][0]["aussi"] = [X]
    jouer(bot, monkeypatch, tx(**ACHAT))
    jouer_comme(bot, monkeypatch, X, tx(**ACHAT))
    soldes, demandes = {W: 0, X: 5}, []
    monkeypatch.setattr(c, "solde_token", lambda w, m: (demandes.append(w), soldes[w])[1])

    def controler():
        bot.p.positions[F]["ouvert"] -= c.CONTROLE_TRADER + 1
        bot.controles.clear()
        surveiller(bot)
        return F in bot.p.positions
    assert [controler() for _ in range(4)] == [True] * 4 and bot.p.positions[F]["absences"] == 0
    soldes[X] = 0
    assert [controler(), controler()] == [True, False] and "n'a plus ce token" in bot.messages[-1]
    soldes[X] = 5
    jouer(bot, monkeypatch, tx(**ACHAT))
    jouer_comme(bot, monkeypatch, X, tx(**ACHAT))
    jouer(bot, monkeypatch, tx(1, 10**6, 0))
    demandes.clear()
    assert controler() and demandes == [X]              # le premier a vendu, on l'a vu : inutile de lui redemander


def test_places_occupees(bot, monkeypatch, capsys):
    monkeypatch.setattr(c, "POSITIONS_MAX", 1)
    bot.traders = {W, X}
    jouer(bot, monkeypatch, tx(**ACHAT))
    jouer_comme(bot, monkeypatch, X, tx(**ACHAT))
    assert list(bot.p.positions) == [F] and "trop de positions ouvertes" in capsys.readouterr().out
    assert bot.p.refus_achat(X, X, reel=True) != "trop de positions ouvertes"   # les vraies sont comptées à part


def test_positions_de_l_ancienne_version(bot, monkeypatch):
    """La version d'avant rangeait les achats fictifs sous l'adresse du coin seule : on les retrouve, et on les vend."""
    jouer(bot, monkeypatch, tx(**ACHAT))
    p = bot.p.positions
    p[M] = p.pop(F)
    p[X] = {**p[M], "reel": True}
    del p[M]["reel"], p[M]["gardes"]                    # la toute première version ne le notait pas
    p[M]["reste"] = .9
    bot.p.sauver()
    bot.p = c.Portefeuille(bot.p.fichier)
    assert sorted(bot.p.positions) == [F, X] and not bot.p.positions[F]["reel"] and bot.p.positions[X]["reel"]
    assert bot.p.positions[F]["gardes"] == {W: .9} and "reste" not in bot.p.positions[F]
    jouer(bot, monkeypatch, tx(1, 10**6, 0))
    assert list(bot.p.positions) == [X] and "Vente fictive de XYZ" in bot.messages[-1]


def test_petites_ventes_regroupees(bot, monkeypatch):
    jouer(bot, monkeypatch, tx(**ACHAT))
    depart = bot.p.positions[F]["quantite"]
    jouer(bot, monkeypatch, tx(1, 100, 90))
    surveiller(bot)
    assert bot.p.positions[F]["quantite"] == depart
    jouer(bot, monkeypatch, tx(1, 90, 70))
    assert bot.p.positions[F]["quantite"] == pytest.approx(depart * 0.7, abs=1)
    surveiller(bot)
    assert bot.p.positions[F]["quantite"] == pytest.approx(depart * 0.7, abs=1)


def test_pas_de_miettes(bot, monkeypatch):
    """Vendre 85 % ne laisserait presque rien : on vend tout."""
    jouer(bot, monkeypatch, tx(**ACHAT), tx(1, 100, 15))
    assert not bot.p.positions and bot.p.e["traders"][W]["copies"] == 1


def test_garder_comme_lui(bot, monkeypatch):
    """Tant qu'il garde, on garde, même si le prix s'effondre. Sauf après 30 jours, ou si le coin est invendable."""
    jouer(bot, monkeypatch, tx(**ACHAT))
    depart = bot.p.positions[F]["quantite"]
    for bot.prix in (100.0, 3000.0):
        surveiller(bot)
        assert bot.p.positions[F]["quantite"] == depart
    assert "valeur 0.29 SOL" in bot.bilan()             # au prix du moment, pas au prix d'achat
    bot.p.positions[F]["ouvert"] -= 31 * 86400
    surveiller(bot)
    assert not bot.p.positions and "30 jours" in bot.messages[-1]
    bot.prix = 1000.0
    jouer(bot, monkeypatch, tx(**ACHAT))
    bot.prix = None
    for _ in range(c.ESSAIS_SANS_ROUTE):
        surveiller(bot)
    assert not bot.p.positions and "perte totale" in bot.messages[-1]


def test_petit_achat(bot, monkeypatch, capsys):
    """Moins de 5 $ : le trader teste, et ces achats-là rapportent moins. Ici, un SOL vaut 100 $."""
    bot.prix = 40.0
    jouer(bot, monkeypatch, tx(-.04, 0, 10**6))
    assert not bot.p.positions and "il n'a mis que 0.04 SOL" in capsys.readouterr().out
    bot.prix = 60.0
    jouer(bot, monkeypatch, tx(-.06, 0, 10**6))
    assert F in bot.p.positions


def test_prendre_le_gain(bot, monkeypatch, capsys):
    """Le coin a triplé : on vend sans attendre le trader, et on ne le rachète pas tant qu'il en garde."""
    jouer(bot, monkeypatch, tx(**ACHAT), tx(1, 10**6, 5 * 10**5))
    bot.prix = 3000.0
    surveiller(bot)
    assert bot.p.positions[F]["cout"] == pytest.approx(.0505)                 # la moitié, vendue avec lui à x1
    bot.prix = 3200.0
    surveiller(bot)
    assert not bot.p.positions and "Raison : il vaut 3 fois ce qu'il a coûté, je prends le gain" in bot.messages[-1]
    assert bot.p.e["traders"][W]["parts"] == pytest.approx(1.02, abs=.01)     # la moitié à x3,1, l'autre à x1
    bot.prix = 1000.0
    jouer(bot, monkeypatch, tx(-1, 5 * 10**5, 15 * 10**5))
    assert not bot.p.positions and "il en avait déjà" in capsys.readouterr().out
    jouer(bot, monkeypatch, tx(-1, 10**4, 10**4 + 10**6))                     # il lui en restait des miettes
    assert F in bot.p.positions


def test_vente_ratee_est_reprise(bot, monkeypatch):
    jouer(bot, monkeypatch, tx(**ACHAT))
    bot.prix = None
    jouer(bot, monkeypatch, tx(1, 500, 0))
    assert F in bot.p.positions
    bot.prix = 1000.0
    surveiller(bot)
    assert not bot.p.positions and "le trader vend" in bot.messages[-1]


def test_vente_jamais_vue_est_rattrapee(bot, monkeypatch):
    jouer(bot, monkeypatch, tx(**ACHAT))
    bot.solde_trader = 0
    for attendu in (True, False):  # il faut deux contrôles de suite
        bot.p.positions[F]["ouvert"] -= c.CONTROLE_TRADER + 1
        bot.controles.clear()
        surveiller(bot)
        assert (F in bot.p.positions) is attendu
    assert "n'a plus ce token" in bot.messages[-1]


def test_coin_parti_sans_vente(bot, monkeypatch):
    """Il envoie tout ailleurs, ou le confie à un ordre : on n'y voit pas de vente, mais il ne l'a plus."""
    def a(bloc, **quoi):
        return {**tx(**quoi), "slot": bloc}
    jouer(bot, monkeypatch, a(10, **ACHAT), a(11, sol=0, avant=10**6, apres=10**5))
    assert F in bot.p.positions                                     # il en garde une partie
    jouer(bot, monkeypatch, a(12, sol=0, avant=10**5, apres=0))
    assert not bot.p.positions and "n'a plus ce token" in bot.messages[-1]
    jouer(bot, monkeypatch, a(20, **ACHAT), a(12, sol=0, avant=10**5, apres=0))
    assert F in bot.p.positions                                     # relu après un redémarrage : c'était avant l'achat


def test_vente_pendant_un_achat(bot, monkeypatch):
    """Le trader revend aussitôt, et sa vente est lue avant son achat : on revend quand même."""
    txs = {"A": tx(**ACHAT), "V": tx(1, 500, 0)}
    monkeypatch.setattr(c, "lire_transaction",
                        lambda s, bloc: (time.sleep(0.15 if s == "A" else 0), txs[s])[1])

    async def f():
        await asyncio.gather(bot.sur_signature(W, "A"), bot.sur_signature(W, "V"))
        await asyncio.sleep(0)
    asyncio.run(f())
    assert not bot.p.positions and bot.p.e["traders"][W]["copies"] == 1


def test_jamais_deux_fois(bot, monkeypatch):
    """La même vente, lue deux fois en même temps, ne compte qu'une fois."""
    jouer(bot, monkeypatch, tx(**ACHAT))
    depart = bot.p.positions[F]["quantite"]
    monkeypatch.setattr(c, "lire_transaction", lambda s, bloc: tx(1, 10**6, 5 * 10**5))

    async def f():
        assert await asyncio.gather(bot._traiter(W, "V"), bot._traiter(W, "V")) == ["ordre"] * 2
        await asyncio.sleep(0)
    asyncio.run(f())
    assert bot.p.positions[F]["quantite"] == pytest.approx(depart / 2, abs=1)


def test_coins_encore_petits(bot, monkeypatch, capsys):
    """Un trader « souple » n'est copié que si le coin vaut encore moins de 200 SOL, au prix que lui a payé."""
    prix = c.analyser_tx(tx(**ACHAT), W)["prix"]
    bot.p.e["selection"]["traders"][0]["souple"] = True
    for valeur, achete in (201, False), (199, True):
        monkeypatch.setattr(c, "infos_token", lambda m, v=valeur: {**BON, "circSupply": v / prix / 10**6, "decimals": 6})
        jouer(bot, monkeypatch, tx(**ACHAT))
        assert bool(bot.p.positions) is achete and ("coin déjà monté" in capsys.readouterr().out) is not achete


def test_vendu_avant_sa_chute(bot, monkeypatch):
    """Les coins des traders « souples » plafonnent, puis s'effondrent : on les vend à 280 SOL de valeur, sans les attendre."""
    monkeypatch.setattr(c, "infos_token", lambda m: {**BON, "circSupply": 125, "decimals": 6})  # 125 SOL à son achat
    for souple in False, True:
        bot.p.e["selection"]["traders"][0]["souple"], bot.prix = souple, 1000.0
        jouer(bot, monkeypatch, tx(**ACHAT))
        bot.prix = 2200.0
        surveiller(bot)
        assert bot.p.positions[F]["offre"] == (125 * 10**6 if souple else 0)
        bot.prix = 2220.0                                         # 1,25 % de moins que le vrai prix : 281 SOL
        surveiller(bot)
        assert (F in bot.p.positions) is not souple
        jouer(bot, monkeypatch, tx(1, 10**6, 0))
    assert "Raison : le coin vaut 280 SOL" in bot.messages[-1]


def test_lancement_d_une_equipe(bot, monkeypatch, capsys):
    """Un coin repéré dès son lancement : il a son plafond, sa cible, et personne à suivre pour le revendre."""
    E = lancements.OUTIL
    cle = f"{M}:{E}"
    monkeypatch.setattr(c, "infos_token", lambda m: {**BON, "circSupply": 1e9, "decimals": 6, "audit": {
        **BON["audit"], "topHoldersPercentage": 90}})
    monkeypatch.setattr(c, "solde_token", None)                   # personne à qui demander s'il a encore le coin
    bot.p.e["selection"]["traders"].append({
        "wallet": E, "nom": "l'équipe du lundi et du jeudi", "resultat": "+40% par copie, à 60% près (20 coins)", "lanceur": True})
    asyncio.run(bot.choisir_traders())
    passe = c.lire_resultat(bot.p.fiche(E)["resultat"])
    assert bot.p.chances(E) > 10 * c.chances(*passe)              # on n'en a pas étudié des milliers avant de la trouver

    def acheter(valeur, il_y_a=780):
        async def f():
            bot.prix = valeur / 10**15 * c.LAMPORTS
            assert await bot.copier_achat(E, {"mint": M, "prix": valeur / 10**15, "en_usd": False, "valeur": valeur,
                                              "montant": "", "quantite": 1, "garde": 1}, time.time() - il_y_a)
            await asyncio.sleep(0)
        asyncio.run(f())
        return cle in bot.p.positions

    def controler(valeur):
        bot.prix = valeur * (1 - c.FRAIS_POOL) / 10**15 * c.LAMPORTS

        async def f():
            await bot.surveiller_position(cle)
            await asyncio.sleep(0)
        asyncio.run(f())
        return cle in bot.p.positions

    async def vendre(raison):
        vendu = await bot.revendre(cle, raison)
        await asyncio.sleep(0)
        return vendu
    assert not acheter(lancements.PLAFOND + 1) and "coin déjà monté" in capsys.readouterr().out
    assert lancements.PLAFOND > c.CAP_SOUPLE + 1 and acheter(c.CAP_SOUPLE + 1)
    message, position = bot.messages[-1], bot.p.positions[cle]
    assert ("Achat fictif de XYZ</b> : 0.1 SOL (10 $)\nLancé il y a 13 min par l&#x27;équipe du lundi et du jeudi\n"
            "Prix : 7 fois celui de sa naissance. Liquidité" in message)
    assert position["equipe"] is False and position["offre"] == 10**15 and bot.wallets() == {W}
    position["ouvert"] -= lancements.DUREE - 60
    assert controler(lancements.CIBLE - 1) and controler(lancements.PLANCHER + 1)         # ni assez monté, ni abandonné
    assert not controler(lancements.CIBLE + 1) and "Raison : le coin vaut" in bot.messages[-1]
    assert cle in bot.p.e["deja"]
    for valeur, age, raison in (lancements.PLANCHER - 1, 60, "laissé tomber"), (200, lancements.DUREE + 1, "toujours pas arrivé"):
        assert acheter(150)
        bot.p.positions[cle]["ouvert"] -= age
        assert not controler(valeur) and raison in bot.messages[-1]
    assert acheter(150) and asyncio.run(vendre("parti sur le grand marché")) and "Raison : parti sur" in bot.messages[-1]
    assert not asyncio.run(vendre("deux fois"))                   # déjà vendu
    assert bot.p.e["traders"][E]["copies"] == 4 and "équipe du lundi et du jeudi : " in bot.bilan()


def test_marche(bot, monkeypatch, tmp_path):
    """Toutes les boucles sont lancées."""
    monkeypatch.setattr(c, "ETAT", tmp_path / "copieur.json")
    monkeypatch.setattr(c, "CLE", tmp_path / "cle")
    lancees = []

    async def sans_fin(boucle):
        lancees.append(boucle.__qualname__)
    monkeypatch.setattr(bot, "sans_fin", sans_fin)
    asyncio.run(bot.marche())
    assert "en marche, argent <b>fictif</b>" in bot.messages[0]
    assert sorted(lancees) == [
        "Copieur.boucle_avis", "Copieur.boucle_positions", "Copieur.boucle_recherche", "Copieur.boucle_traders",
        "Copieur.boucle_veille", "Guetteur.boucle_coins", "Guetteur.boucle_naissances", "Preuves.boucle_carnet",
        "Preuves.boucle_debuts", "Preuves.boucle_veille", "Telecommande.ecouter"]
    assert "Traders trouvés sur tout le marché" not in bot.bilan()
    bot.preuves.bons, bot.preuves.debuts = {W: (3, W)}, {W: ("", time.time())}
    assert bot.bilan().endswith("Suivis en ce moment : 1. Copies en cours : 0")


def test_lancements_en_plus_des_traders(bot, monkeypatch):
    """L'équipe ne prend la place de personne, et n'est pas un wallet à surveiller. Mais elle passe aussi son essai."""
    monkeypatch.setattr(c, "TRADERS_MAX", 1)
    E, e = lancements.OUTIL, bot.p.e
    e["selection"]["traders"].append({"wallet": E, "nom": "équipe", "resultat": "+40% par copie, à 60% près (20 coins)",
                                      "lanceur": True})
    asyncio.run(bot.choisir_traders())
    assert bot.traders == {W, E} and bot.wallets() == {W} and bot.p.lanceur(E) and not bot.p.lanceur(W)
    assert "🧪" in bot.ligne(E) and not bot.p.approuve(E)
    e["traders"][E] = {"copies": c.ESSAI_TRADER, "gagnantes": 0, "gain": -1.5, "parts": -15.0, "carres": 15.0}
    asyncio.run(bot.choisir_traders())
    assert bot.traders == {W}                                     # toutes ses copies ont tout perdu : écartée


def test_equipe(monkeypatch):
    """Ceux qui ont lancé un coin : ils en ont pris au moins 5 % dans les tout premiers blocs, et ils ont signé."""
    def solde(i, qui, n, mint=M):
        return {"accountIndex": i, "mint": mint, "owner": qui, "uiTokenAmount": {"amount": str(n)}}

    def trade(n, *soldes, err=None):
        comptes = [("gros", True), ("compte gros", False), ("reserve", False), ("petit", True), ("compte petit", False),
                   ("autre compte", False)]
        return {"transaction": {"signatures": [f"s{n}"], "accountKeys": [
            {"pubkey": x, "signer": signe} for x, signe in comptes]}, "meta": {"err": err, "postTokenBalances": list(soldes)}}
    naissance = [trade(1, solde(2, "reserve", 1000)), trade(2, solde(1, "gros", 300), solde(2, "reserve", 700)),
                 trade(3, solde(4, "petit", 49), solde(5, "gros", 900, mint=X)), trade(4, solde(4, "petit", 800), err={"x": 1}),
                 trade(5, solde(1, "gros", 550), solde(2, "reserve", 401))]
    blocs, pages, demandes, pauses = {70: naissance}, [], [], []

    def rpc(methode, mint, options, patience):
        demandes.append(options.get("before"))
        return pages[len(demandes) - 1]

    def bloc(url, lire, corps, **k):
        demandes.append(corps["params"][0])
        return lire(json.dumps({"result": {"blockTime": 1, "transactions": blocs[corps["params"][0]]}}).encode())

    def qui(offre, *liste):
        pages[:], demandes[:], pauses[:] = liste, [], []
        return c.equipe(M, offre)
    monkeypatch.setattr(c, "rpc", rpc)
    monkeypatch.setattr(c, "http_json", bloc)
    monkeypatch.setattr(c.time, "sleep", pauses.append)
    monkeypatch.setattr(c, "LUES", c.OrderedDict())

    def signatures(*slots, err=None):
        return [{"slot": n, "signature": f"b{n}", "err": err} for n in slots]
    debut = signatures(200, 73, 70, 70) + signatures(60, err={"x": 1})                       # une création ratée ne compte pas
    assert qui(1000, debut) == (70, ["compte gros"]) and demandes == [None, 70] and not pauses                # 49 : trop peu
    assert qui(980, debut)[1] == ["compte gros", "compte petit"] and not c.LUES
    foule = signatures(*[300] * 1000)
    assert qui(1000, foule, foule, debut)[1] == ["compte gros"]                              # on remonte, sans se presser
    assert demandes == [None, "b300", "b300", 70] and pauses == [2, 2]
    assert qui(1000, *[foule] * c.NAISSANCE_MAX) == (0, []) and len(demandes) == c.NAISSANCE_MAX
    with pytest.raises(c.ErreurApi, match="introuvable"):
        qui(1000, signatures(60, err={"x": 1}))
    # Coin né le 26 décembre : l'équipe n'achète que deux blocs plus tard, et un robot s'est glissé avant elle.
    blocs = {70: naissance[:1], 71: [trade(6, solde(4, "petit", 220))], 72: [trade(7, solde(1, "gros", 370))],
             75: [trade(8, solde(4, "petit", 0))]}
    assert qui(1000, signatures(75, 72, 71, 70)) == (72, ["compte petit", "compte gros"])
    assert demandes == [None, 70, 71, 72] and pauses == [3, 3]
    blocs[72], blocs[80] = [trade(7, solde(1, "gros", 60))], []
    assert qui(1000, signatures(81, 80, 75, 72, 71, 70)) == (80, ["compte gros"])
    assert demandes == [None, 70, 71, 72, 75, 80]                                            # deux secondes, pas plus
    blocs = {70: naissance[:1]}
    assert qui(1000, signatures(70)) == (70, [])                                             # personne : ce n'est pas l'équipe


def test_part_gardee(monkeypatch):
    """Ce que l'équipe garde encore. Fermé, son compte est vide ; un serveur trop en retard n'a pas le droit de répondre."""
    def rpc(methode, comptes, options, patience):
        assert (methode, comptes, options["minContextSlot"]) == ("getMultipleAccounts", ["a", "b", "ferme"], 70)
        assert options["dataSlice"] == {"offset": 64, "length": 8}                 # le solde d'un compte de tokens
        return {"value": [{"data": [c.base64.b64encode(n.to_bytes(8, "little")).decode(), "base64"]} for n in (300, 200)] + [None]}
    monkeypatch.setattr(c, "rpc", rpc)
    assert c.part_gardee(70, ["a", "b", "ferme"], 1000) == .5


@pytest.fixture
def lance(bot, monkeypatch):
    """Un coin de 125 SOL, acheté il y a deux minutes comme un trader « souple ». `reste` : ce que l'équipe en garde."""
    monkeypatch.setattr(c, "infos_token", lambda m: {**BON, "circSupply": 125, "decimals": 6})
    bot.p.e["selection"]["traders"][0]["souple"] = True
    bot.demandes, bot.reste, bot.gros = [], .5, ["gros"]

    def equipe(mint, offre):
        bot.demandes.append((mint, offre))
        if bot.gros is None:
            raise c.ErreurApi("refusé")
        return 70, bot.gros

    def part_gardee(bloc, comptes, offre):
        bot.demandes.append((bloc, comptes, offre))
        if bot.reste is None:
            raise c.ErreurApi("refusé")
        return bot.reste
    monkeypatch.setattr(c, "equipe", equipe)
    monkeypatch.setattr(c, "part_gardee", part_gardee)
    jouer(bot, monkeypatch, tx(**ACHAT))
    surveiller(bot)
    assert not bot.demandes                                       # la première minute, Solana sert à voir les trades
    bot.p.positions[F]["ouvert"] -= 120
    bot.messages.clear()
    return bot


def test_deuxieme_achat(lance, monkeypatch):
    """Quand l'équipe qui a lancé le coin n'en a presque plus, on en rachète, trois fois plus. Une seule fois."""
    p, avant = lance.p.positions[F], lance.p.e["solde"]
    surveiller(lance)
    assert p["equipe"] == [70, ["gros"]] and lance.demandes == [(M, 125 * 10**6)]
    surveiller(lance)
    lance.reste = .10
    surveiller(lance)
    assert lance.demandes[1:] == [(70, ["gros"], 125 * 10**6)] * 2 and not p.get("partie")     # elle en a encore
    lance.reste, lance.prix = .09, 1100.0
    surveiller(lance)
    assert p["partie"] and not lance.messages and p["cout"] == pytest.approx(.101)   # d'abord, un nouveau prix
    relu = c.Portefeuille(lance.p.fichier).positions[F]
    assert (relu["partie"], relu["equipe"]) == (True, [70, ["gros"]])                # même si le bot redémarre
    surveiller(lance)
    assert "Deuxième achat fictif de XYZ</b> : 0.3 SOL (30 $)" in lance.messages[0] and not lance.sonneries
    assert "Prix : +9%" in lance.messages[0]                                        # frais compris
    assert lance.p.e["solde"] == pytest.approx(avant - .301) and p["mise"] == p["cout"] == pytest.approx(.402)
    assert p["quantite"] == pytest.approx(99_000 + 270_000, abs=2) and p["equipe"] is False and p["gain"] == 0
    for _ in range(3):
        surveiller(lance)
    assert len(lance.messages) == 1 and len(lance.demandes) == 4                    # ni troisième achat, ni question de plus
    lance.prix = 1500.0
    jouer(lance, monkeypatch, tx(1, 10**6, 0))
    assert not lance.p.positions and "Vente fictive" in lance.messages[1]
    copies, parts, _ = lance.p.copies(W)
    assert copies == 1 and parts == pytest.approx((.369 * 1.5 * .99 - .001) / .402 - 1, abs=1e-4)  # par SOL mis en tout


def test_deuxieme_achat_refuse(lance, monkeypatch):
    """Pas de deuxième achat si le coin s'effondre, s'il vaut déjà trop, si une vente attend, ou si l'argent manque."""
    p = lance.p.positions[F]
    depart = {**p, "equipe": [70, ["gros"]], "partie": True, "haut": 125, "gardes": {W: 1.0}}

    def pret(prix=1000.0, **quoi):
        """L'équipe est partie : il ne reste qu'à racheter. Est-ce qu'il le fait ?"""
        p.update({**depart, **quoi})
        lance.prix = prix
        surveiller(lance)
        return p["cout"] > .2
    assert not pret(690.0) and p["equipe"] is False               # 125 SOL au plus haut, 87 maintenant : il s'effondre
    lance.prix = 1000.0
    surveiller(lance)
    assert p["cout"] < .2                                         # et même s'il remonte
    assert not pret(haut=183) and p["equipe"] is False            # il valait bien plus avant
    assert not pret(690.0, haut=None) and p["equipe"] is False    # tombé dès la première minute, sans qu'on ait vu plus haut
    assert pret(haut=170) and pret(890.0)
    assert not pret(1590.0) and p["equipe"] and p["haut"] == pytest.approx(201.3, abs=.1)      # il vaut déjà 201 SOL
    lance.prix = 1570.0
    surveiller(lance)
    assert p["cout"] > .2                                         # redescendu un peu : 199 SOL
    assert not pret(offre=0)                                      # ce n'est pas un trader « souple »
    monkeypatch.setattr(lance, "_vendre", lambda *a: asyncio.sleep(0))
    assert not pret(gardes={W: .7}) and p["equipe"]               # il a vendu, mais notre vente ne passe pas
    assert pret(gardes={W: .8, X: .2})                            # il a vendu un peu, mais on ne vend pas encore
    with monkeypatch.context() as m:
        m.setattr(lance, "_trader_parti", lambda cle: asyncio.sleep(0, True))
        assert not pret() and p["equipe"]                         # il n'a plus rien, mais notre vente ne passe pas
    lance.p.e["solde"] = .3
    assert not pret() and p["equipe"]                             # pas assez d'argent
    lance.p.e["solde"] = .302
    monkeypatch.setattr(lance, "devis_achat", lambda *a: (int(3e8 / 1180), None))
    assert not pret() and p["equipe"]                             # le prix vient de prendre 16 %
    monkeypatch.setattr(lance, "devis_achat", lambda *a: (int(3e8 / 1130), None))
    assert pret()
    lance.p.e["solde"] = .302

    def devis(*a):                                                # un autre achat passe pendant ce temps
        lance.p.e["solde"] = .2
        return int(3e8 / 1000), None
    monkeypatch.setattr(lance, "devis_achat", devis)
    assert not pret() and p["equipe"] and lance.p.e["solde"] == .2


def test_vente_pendant_les_questions(lance, monkeypatch):
    """Le trader vend pendant que le bot interroge Solana sur l'équipe : la vente n'attend pas, et on ne rachète pas."""
    questions = []

    def lente(nom, reponse):
        def f(*a):
            questions.append(nom)
            time.sleep(.3)
            return reponse
        monkeypatch.setattr(c, nom, f)
    monkeypatch.setattr(c, "lire_transaction", lambda s, bloc: tx(1, 10**6, 0))

    async def ensemble():
        tour, debut = asyncio.create_task(lance.surveiller_position(F)), time.time()
        while not questions:
            await asyncio.sleep(.01)
        await lance.sur_signature(W, f"vente {time.time()}")
        vendu = time.time() - debut
        await tour
        return vendu
    p = lance.p.positions[F]
    for nom, reponse, etat in ("equipe", (70, ["gros"]), {}), ("part_gardee", .01, {"equipe": [70, ["gros"]]}):
        lente(nom, reponse)
        lance.p.positions[F] = {**p, "gardes": {W: 1.0}, **etat}
        questions.clear()
        assert asyncio.run(ensemble()) < .25 and questions == [nom] and not lance.p.positions
    assert not c.Portefeuille(lance.p.fichier).positions and "Deuxième" not in "".join(lance.messages)


def test_vente_pendant_le_deuxieme_achat(lance, monkeypatch):
    """Le trader vend au moment même du deuxième achat : la vente attend sa fin, et tout est revendu. Rien n'est oublié."""
    devis, demandes, solde = lance.devis_achat, [], lance.p.e["solde"]
    lance.p.positions[F].update({"equipe": [70, ["gros"]], "partie": True})

    def lent(*a):
        demandes.append(a)
        time.sleep(.2)
        return devis(*a)
    monkeypatch.setattr(lance, "devis_achat", lent)
    monkeypatch.setattr(c, "lire_transaction", lambda s, bloc: tx(1, 10**6, 0))

    async def ensemble():
        tour = asyncio.create_task(lance.surveiller_position(F))
        while not demandes:
            await asyncio.sleep(.01)
        await lance.sur_signature(W, f"vente {time.time()}")
        await tour
        await asyncio.sleep(0)
    asyncio.run(ensemble())
    assert not lance.p.positions and [("Deuxième achat" in m, "Vente fictive" in m) for m in lance.messages] == [
        (True, False), (False, True)]
    assert lance.p.copies(W)[0] == 1 and lance.p.e["solde"] - solde == pytest.approx(.396 * .99 - .001 - .301)


def test_vendu_juste_avant_le_deuxieme_achat(lance):
    """Une vente est en cours quand le bot veut racheter : il attend sa fin, puis renonce."""
    p = lance.p.positions[F]
    p.update({"equipe": [70, ["gros"]], "partie": True})

    async def ensemble():
        async with lance.verrou(M):
            tour = asyncio.create_task(lance.renforcer(F, 125))
            await asyncio.sleep(.01)
            lance._solder(F, p["quantite"], .1, "le trader vend")
        await tour
        await asyncio.sleep(0)
    asyncio.run(ensemble())
    assert not lance.p.positions and "Deuxième" not in "".join(lance.messages)


def test_equipe_inconnue(lance, capsys):
    """Solana refuse de dire qui a lancé le coin, ou ce qu'il en reste : on redemande. Personne ne l'a lancé en gros : rien."""
    p, lance.gros = lance.p.positions[F], None
    surveiller(lance)
    assert p["equipe"] is None and "à refaire" in capsys.readouterr().out
    lance.gros, lance.reste = ["gros"], None
    surveiller(lance)
    surveiller(lance)
    assert p["equipe"] == [70, ["gros"]] and not p.get("partie") and "à refaire" in capsys.readouterr().out
    p["equipe"], lance.gros = None, []
    surveiller(lance)
    surveiller(lance)
    assert p["equipe"] is False and len(lance.demandes) == 4 and not lance.messages
    del p["equipe"]                                               # acheté par une version plus ancienne du bot
    surveiller(lance)
    assert p["equipe"] is False


def envoi(vers, sol=1.0, **autres):
    """W envoie des SOL à quelqu'un."""
    n = round(sol * 1e9)
    return {"blockTime": time.time(), "transaction": {"message": {"accountKeys": [
        {"pubkey": "payeur", "signer": True}, {"pubkey": W, "signer": True}, {"pubkey": vers, "signer": False}]}},
        "meta": {"err": None, "fee": 5000, "preBalances": [10**9, 10**11, 7], "postBalances": [10**9 - 5000, 10**11 - n, 7 + n],
                 "preTokenBalances": [], "postTokenBalances": [], **autres}}


def test_nouveau_compte_d_echange(bot, monkeypatch):
    """Un trader suivi envoie son argent à un nouveau compte. Si deux de ses wallets le font, ce compte est à lui, et ses
    prochains wallets y enverront sans doute le leur."""
    fiche, echange, connu, neuf = bot.p.e["selection"]["traders"][0], "E" * 44, "A" * 44, "D" * 44
    fiche.update(echange=echange, depots=[connu], aussi=[X])
    garde = {cle: tx(0, 5, 5)["meta"][cle] for cle in ("preTokenBalances", "postTokenBalances")}
    jouer(bot, monkeypatch, envoi(neuf, .1), envoi(neuf, err={"x": 1}), envoi(neuf, **garde), envoi(neuf, -1), tx(-1))
    assert not bot.p.e["envois"] and not bot.p.positions
    jouer(bot, monkeypatch, envoi(neuf), envoi(neuf, 2), envoi(echange), envoi(X))
    assert bot.p.e["envois"] == {neuf: [W], echange: [W], X: [W]}
    assert [f["depots"] for f, *_ in bot.personnes()] == [[connu]]  # un seul de ses wallets : c'est peut-être un ami
    for vers in connu, neuf, echange, X:
        jouer_comme(bot, monkeypatch, "Z" * 44, envoi(vers))        # quelqu'un d'autre
    assert [f["depots"] for f, *_ in bot.personnes()] == [[connu]]
    for vers in neuf, echange, connu, "W" * 43 + "2":
        jouer_comme(bot, monkeypatch, X, envoi(vers))
    bot.p.noter_envoi("Z" * 44, X)
    bot.p.noter_envoi(X, X)
    assert [f["depots"] for f, *_ in bot.personnes()] == [[connu, neuf]] and fiche["depots"] == [connu]
    for n in range(98):
        bot.p.noter_envoi(W, str(n))
    assert [*c.Portefeuille(bot.p.fichier).e["envois"]][:4] == ["W" * 43 + "2", X, "0", "1"]  # les cent derniers, dans l'ordre


def test_entourage(bot, monkeypatch):
    """Chaque achat d'un trader suivi, copié ou non, sert à la recherche : qui d'autre achète ce coin ?"""
    notes = []
    bot.chercheur = types.SimpleNamespace(noter_achat=lambda *a: notes.append(a))
    jouer(bot, monkeypatch, tx(**ACHAT), tx(1, 500, 250), tx(1, 0, 0))
    assert [n[:2] + n[3:] for n in notes] == [(W, M, False)] and bot.p.positions
    bot.prix = None                                     # achat ignoré : le coin compte quand même
    bot.p.e["trouves"] = [{"wallet": X, "nom": "x", "resultat": "+9%", "depuis": 0, "souple": True}, {"wallet": "Y"}]
    assert bot.p.souple(X) and not bot.p.souple(W) and not bot.p.souple("Y")
    bot.p.e["selection"]["traders"][0]["souple"] = True
    jouer(bot, monkeypatch, tx(**ACHAT))
    assert len(notes) == 2 and notes[1][3] is True
    bot.traders = set()                                 # on tient encore son coin, mais on ne le suit plus
    jouer(bot, monkeypatch, tx(**ACHAT))
    assert len(notes) == 2


class Chaine:
    """Fausse blockchain : les transactions d'un wallet, une par minute depuis 80 minutes."""
    def __init__(self, monkeypatch):
        self.txs, self.illisibles, self.lues = {}, set(), []
        self.recentes = None                            # celles que Solana retrouve quand ses archives sont en panne
        self.retard = 0                                 # celles que la liste ne montre pas encore
        self.bloc = None                                # serveur en retard
        self.demandes, self.quota = [], 10**6           # listes demandées, et combien Solana en accepte
        self.compte = "dollars"                         # celui avec lequel le trader paie
        self.blocs, self.sans_bloc = [], 0              # blocs lus en entier, et combien de fois Solana ne les a pas encore
        monkeypatch.setattr(c, "rpc", self.rpc)
        monkeypatch.setattr(c, "lire_transaction", self.lire)
        monkeypatch.setattr(c, "trades_du_bloc", self.lire_bloc)

    def ajouter(self, signature, t, age=None):
        t["blockTime"] = int(time.time()) - (60 * (80 - len(self.txs)) if age is None else age)
        t["slot"] = len(self.txs) + 1
        self.txs[signature] = t

    def rpc(self, methode, sujet, options, delai=10, patience=None):
        if methode == "getTokenAccountsByOwner":
            return {"value": [{"pubkey": "dollars"}]}
        if methode == "getMultipleAccounts":            # chaque trade change les dollars du wallet
            bloc = self.bloc or len(self.txs)
            trades = [n for n in list(self.txs)[:bloc] if "PUB" not in n]
            return {"context": {"slot": bloc}, "value": [{"lamports": 0, "data": [f"{len(trades)} $", "base64"]}
                                                         if compte == self.compte else None for compte in sujet]}
        assert methode == "getSignaturesForAddress"
        self.demandes.append(sujet)
        if len(self.demandes) > self.quota:
            raise c.ErreurApi("code 429")
        # Des dollars reçus n'apparaissent que dans la liste de son compte en dollars, et les publicités jamais.
        noms = [n for n in self.txs if ("PUB" if sujet == "dollars" else "DEPOT") not in n][::-1]
        chaudes = noms[:self.recentes]
        noms = noms[self.retard:]
        if options.get("until") in noms:                # comme le vrai serveur : introuvable = toute la liste
            noms = noms[:noms.index(options["until"])]
        noms = noms[:options["limit"]]
        if self.recentes is not None and (len(noms) < options["limit"] or not set(noms) <= set(chaudes)):
            raise c.ErreurApi("api.mainnet-beta.solana.com : TimeoutError")
        return [{"signature": n, "err": self.txs[n]["meta"]["err"], "blockTime": self.txs[n]["blockTime"],
                 "slot": self.txs[n]["slot"]} for n in noms]

    def lire_bloc(self, bloc, compte):
        self.blocs.append(bloc)
        if len(self.blocs) <= self.sans_bloc:
            raise c.ErreurApi("Block not available for slot 2")
        return [n for n, t in self.txs.items() if t["slot"] == bloc and compte == self.compte]

    def lire(self, signature, bloc):
        self.lues.append(signature)
        assert bloc in (0, self.txs[signature]["slot"])
        if signature in self.illisibles:
            raise c.ErreurApi("illisible")
        return self.txs[signature]


def test_passage(bot, monkeypatch):
    """Des tours séparés, comme sur GitHub : chaque tour relit l'état laissé par le précédent."""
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
    assert "Copieur en marche" in bot.messages[0] and "&lt;Toto&gt;</a> : 0% (0 copie)" in bot.messages[1]
    assert not p.positions and not chaine.lues          # on ne copie que ce qui vient après
    assert repere(tour()) == "VIEIL ACHAT" and not bot.messages

    chaine.ajouter("SPAM", tx(**spam))
    chaine.ajouter("ACHAT", tx(**ACHAT))
    chaine.ajouter("ECHEC", tx(-1, 0, 9, err={"x": 1}))
    p = tour()
    assert F in p.positions and "Achat fictif" in bot.messages[0] and len(bot.messages) == 1
    assert chaine.lues == ["SPAM", "ACHAT"] and repere(p) == "ACHAT"

    chaine.ajouter("VENTE 1", tx(1, 10**6, 6 * 10**5))
    chaine.ajouter("VENTE 2", tx(1, 6 * 10**5, 0))
    chaine.illisibles = {"VENTE 1"}
    assert F in tour().positions and chaine.lues == ["VENTE 1"]  # on attend, sans sauter à la vente 2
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
    assert F in p.positions and repere(p) == "ACHAT 2"
    p.e["reperes"][W]["signature"] = "DISPARUE"         # repère perdu : ne pas rejouer les anciennes ventes
    p.sauver()
    p = tour()
    assert F in p.positions and "VENTE 1" not in chaine.lues and "REVENTE" not in chaine.lues
    p.positions.clear()

    p.e["traders"][W] = {"copies": c.ESSAI_TRADER, "gagnantes": 0, "gain": -0.1}
    p.sauver()
    p = tour()                                          # trader perdant : écarté, et on le dit
    assert bot.messages == [c.AUCUN] and p.e["reperes"] == {}


def vite(monkeypatch):
    for nom, valeur in (("PAUSE_VEILLE", 0.002), ("RELECTURE_S", 0.01), ("PAUSES_RECHERCHE", (0.01,) * 20)):
        monkeypatch.setattr(c, nom, valeur)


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
    vite(monkeypatch)
    chaine = Chaine(monkeypatch)
    chaine.ajouter("VIEUX", tx(**ACHAT))
    repere = lambda: bot.p.e["reperes"].get(W, {}).get("signature")
    veiller(bot, lambda: repere() == "VIEUX")           # trader tout juste choisi : on ne copie que la suite
    assert not chaine.lues

    chaine.ajouter("A", tx(**ACHAT))
    veiller(bot, lambda: F in bot.p.positions and repere() == "A")
    chaine.ajouter("V", tx(1, 10**6, 5 * 10**5))
    veiller(bot, lambda: repere() == "V")
    assert "Achat" in bot.messages[0] and "(en partie)" in bot.messages[1]
    assert chaine.lues == ["A", "V"]

    # Après un redémarrage, un serveur en retard ne connaît pas encore « V » : la vente n'est pas recomptée.
    reste, demandes = bot.p.positions[F]["quantite"], []
    bot.vues.clear()
    with monkeypatch.context() as m:
        m.setattr(c, "RELECTURE_MAX", 0)
        m.setattr(c, "rpc", lambda methode, *a, **k: chaine.rpc(methode, *a) if "Signatures" not in methode else (
            demandes.append(a) or [{"signature": n, "err": None, "blockTime": chaine.txs[n]["blockTime"],
                                    "slot": chaine.txs[n]["slot"]} for n in ("A", "VIEUX")]))
        veiller(bot, lambda: len(demandes) > 5)
    assert repere() == "V" and bot.p.positions[F]["quantite"] == reste and chaine.lues == ["A", "V"]

    # Solana ne répond plus, mais la ligne directe marche encore : on voit toujours les trades, rien à dire.
    bot.messages.clear()
    with monkeypatch.context() as m:
        m.setattr(c, "SILENCE_MAX", 0.05)
        m.setattr(c, "rpc", lambda *a, **k: demandes.append(a) or (_ for _ in ()).throw(c.ErreurApi("code 503")))
        demandes.clear()
        bot.en_ligne = time.time() + .2
        veiller(bot, lambda: time.time() > bot.en_ligne and len(demandes) > 20)
        assert not bot.messages
        bot.en_ligne = 0

    # Solana ne répond plus ; le trader vend le reste pendant ce temps.
    chaine.ajouter("FIN", tx(1, 5 * 10**5, 0))
    with monkeypatch.context() as m:
        m.setattr(c, "SILENCE_MAX", 0.05)
        m.setattr(c, "rpc", lambda *a, **k: (_ for _ in ()).throw(c.ErreurApi("code 503")))

        def reparer():
            if bot.messages:
                m.setattr(c, "rpc", chaine.rpc)
            return len(bot.messages) == 3
        veiller(bot, reparer)
    assert "ne répond plus" in bot.messages[0] and not bot.p.positions
    assert sorted("Vente" in t for t in bot.messages[1:]) == [False, True]  # la vente, et « répond de nouveau »


@pytest.mark.parametrize("compte", ["dollars", W])
def test_archives_en_panne(bot, monkeypatch, compte):
    """Solana ne retrouve plus que les toutes dernières transactions : achats et ventes sont copiés quand même."""
    vite(monkeypatch)
    chaine = Chaine(monkeypatch)
    chaine.compte = compte
    for n in range(20):
        chaine.ajouter(f"VIEUX {n}", tx(**ACHAT))
    chaine.recentes, chaine.sans_bloc = 0, 10**6        # aucun bloc non plus
    veiller(bot, lambda: W in bot.muets and W in bot.soldes)  # trader tout juste choisi, mais sa liste est illisible
    bot.p.e["reperes"][W]["heure"] -= 5

    chaine.ajouter("A", tx(**ACHAT), age=0)
    chaine.recentes = 1
    veiller(bot, lambda: F in bot.p.positions)
    depart = bot.p.positions[F]["quantite"]
    chaine.ajouter("PUB", tx(sol=0, avant=5, apres=5), age=0)
    veiller(bot, lambda: bot.bloc[1] == 22)                # une publicité ne change pas son solde : on ne la voit pas
    assert chaine.lues == ["A"]
    chaine.ajouter("V", tx(1, 10**6, 5 * 10**5), age=0)
    chaine.retard, chaine.recentes = 1, 2               # et elle cache d'abord la vente
    chaine.demandes.clear()

    def fin():
        if chaine.demandes.count(compte) > 5:
            chaine.retard = 0
        return bot.p.positions[F]["quantite"] < depart
    veiller(bot, fin)
    lues = ["A", "V"] if compte == "dollars" else ["A", "PUB", "V"]
    assert chaine.lues == lues and W in bot.muets
    repere = bot.p.e["reperes"][W]
    assert repere["signature"] == "" and repere["faits"] == ["A", "V"]

    reste = bot.p.positions[F]["quantite"]              # redémarrage, et les archives répondent de nouveau
    b = c.Copieur(c.Portefeuille(bot.p.fichier))
    b.dire, b.traders, chaine.recentes = bot.dire, {W}, None
    veiller(b, lambda: b.p.e["reperes"][W]["signature"] == "V")
    assert set(chaine.lues[len(lues):]) <= {"PUB"} and b.p.positions[F]["quantite"] == reste
    assert b.p.e["reperes"][W]["faits"] == []


def test_relectures_etalees(bot, monkeypatch):
    """Une relecture à la fois : ensemble, elles prendraient toutes les listes que Solana accepte."""
    vite(monkeypatch)
    monkeypatch.setattr(c, "RELECTURE_S", 0.6)
    Chaine(monkeypatch)
    bot.traders, relues = {W, "a", "b"}, []

    async def rattraper(w):
        relues.append((w, time.time()))
        while w == "a" and len(relues) < 7:             # Solana fouille ses archives : les autres n'attendent pas
            await asyncio.sleep(.01)
    monkeypatch.setattr(bot, "rattraper", rattraper)
    veiller(bot, lambda: len(relues) == 7)
    noms, heures = [w for w, _ in relues], [h for _, h in relues]
    assert sorted(noms[:3]) == sorted(bot.traders) and heures[2] - heures[0] < .3   # au démarrage, tous sans attendre
    assert noms[3:] == [w for w in noms[:3] if w != "a"] * 2
    assert all(b - a > .15 for a, b in zip(heures[2:], heures[3:]))


def test_achat_vu_apres_la_vente(bot, monkeypatch):
    """La liste complète arrive après coup, avec un achat que le trader a déjà revendu : on ne le copie pas."""
    vite(monkeypatch)
    chaine = Chaine(monkeypatch)
    chaine.ajouter("VIEUX", tx(**ACHAT))
    veiller(bot, lambda: bot.p.e["reperes"].get(W, {}).get("signature") == "VIEUX" and W in bot.soldes)
    chaine.ajouter("A", tx(**ACHAT), age=1)
    chaine.ajouter("V", tx(1, 10**6, 0), age=0)
    chaine.recentes, bot.solde_trader = 1, 0
    veiller(bot, lambda: "V" in chaine.lues and W in bot.muets)
    assert chaine.lues == ["V"]
    chaine.recentes = None
    veiller(bot, lambda: bot.p.e["reperes"][W]["signature"] == "V")
    assert chaine.lues == ["V", "A"] and not bot.p.positions and not bot.messages


def test_depot_puis_achat(bot, monkeypatch):
    """Il reçoit des dollars, puis achète aussitôt. Solana n'accepte que dix demandes de liste toutes les dix secondes :
    si le dépôt les prenait toutes, on ne verrait l'achat qu'à la relecture suivante."""
    vite(monkeypatch)
    chaine = Chaine(monkeypatch)
    chaine.ajouter("VIEUX", tx(**ACHAT))
    veiller(bot, lambda: bot.p.e["reperes"].get(W, {}).get("signature") == "VIEUX" and W in bot.soldes)
    monkeypatch.setattr(bot, "rattraper", lambda w: asyncio.sleep(0))
    chaine.demandes.clear()
    chaine.quota = 10

    def fin():
        if "DEPOT" not in chaine.txs:
            chaine.ajouter("DEPOT", tx(sol=0, avant=5, apres=5), age=1)
        elif "DEPOT" in chaine.lues and "A" not in chaine.txs:
            chaine.ajouter("A", tx(**ACHAT), age=0)
        return F in bot.p.positions
    veiller(bot, fin)
    assert chaine.lues == ["DEPOT", "A"] and chaine.demandes == ["dollars"] * 4


def test_listes_refusees(bot, monkeypatch):
    """Solana refuse ses listes juste au moment d'un achat : on trouve l'achat dans le bloc où il se cache. Et si Jupiter
    flanche à ce moment-là, on réessaie sans attendre la relecture suivante."""
    vite(monkeypatch)
    for nom in ("PAUSES_AVIS", "PAUSES_BLOC"):
        monkeypatch.setattr(c, nom, (0.01, 0.01))
    chaine = Chaine(monkeypatch)
    chaine.ajouter("VIEUX", tx(**ACHAT))
    veiller(bot, lambda: bot.p.e["reperes"].get(W, {}).get("signature") == "VIEUX" and W in bot.soldes)
    monkeypatch.setattr(bot, "rattraper", lambda w: asyncio.sleep(0))
    infos, pannes = c.infos_token, [c.ErreurApi("code 429")]
    monkeypatch.setattr(c, "infos_token", lambda m: infos(m) if not pannes else (_ for _ in ()).throw(pannes.pop()))
    chaine.quota, chaine.sans_bloc, bot.priorite = 0, 3, 0  # personne n'arrive à lire le bloc 2 : on passe au suivant
    chaine.ajouter("RATE", tx(err="refusé"), age=0)
    chaine.ajouter("A", tx(**ACHAT), age=0)
    veiller(bot, lambda: F in bot.p.positions, 1)
    assert chaine.blocs == [2, 2, 2, 3] and not pannes
    assert time.time() + 10 < bot.priorite                  # la recherche de traders attend

    # La veille n'avait plus de réponse depuis longtemps : il y aurait trop de blocs à lire.
    chaine.blocs.clear()
    asyncio.run(asyncio.wait_for(bot.regarder(W, 2, "dollars", 2 + c.BLOCS_MAX + 1), 2))
    assert not chaine.blocs
    chaine.quota = 10**6                                    # une liste, même vide, vaut mieux que des blocs
    monkeypatch.setattr(c, "ATTENTE_BLOCS", 0.1)
    monkeypatch.setattr(c, "PAUSES_RECHERCHE", (0.01,) * 5)
    asyncio.run(asyncio.wait_for(bot.regarder(W, 3, "dollars", 4), 2))
    assert not chaine.blocs


def test_solana_previent(bot, monkeypatch):
    """Solana annonce lui-même les trades : on les copie, même s'il ne donne plus aucune liste ni aucun compte."""
    vite(monkeypatch)
    monkeypatch.setattr(c, "PAUSES_AVIS", (0.01,) * 50)
    chaine, appels, pauses = Chaine(monkeypatch), [], []
    monkeypatch.setattr(c, "rpc", lambda *a, **k: (_ for _ in ()).throw(c.ErreurApi("code 429")))
    dormir = asyncio.sleep

    async def sleep(secondes, *a):
        pauses.append(secondes)
        await dormir(min(secondes, .01))

    async def ecouter(url, wallets, recu, continuer):
        appels.append(wallets)
        if len(appels) in (2, 3):                       # deux pannes de suite
            raise c.avis.Coupee("Solana a raccroché")
        if len(appels) == 1:
            chaine.ajouter("A", tx(**ACHAT), age=2)
            chaine.illisibles = {"A"}                   # il l'annonce, mais on ne peut pas encore la lire
            recu(W, "A", 1)
            await dormir(.05)
            assert not bot.p.positions
            chaine.illisibles = set()
        if len(appels) == 4:
            chaine.ajouter("V", tx(1, 10**6, 5 * 10**5), age=1)
            recu(W, "V", 2)
            recu(W, "A", 1)                             # déjà copiée
            await dormir(.05)
            bot.traders = {W, "nouveau"}
        if len(appels) == 5:                            # coupée, mais elle avait bien tenu : rouverte tout de suite
            assert not bot.en_ligne                     # les autres n'ont pas tenu assez pour compter
            monkeypatch.setattr(c, "LIGNE_MIN", 0)
            raise c.avis.Coupee("Solana a raccroché")
        while continuer():
            await dormir(.01)
            if len(appels) == 1 and bot.p.positions:
                raise c.avis.Coupee("Solana ne répond plus")

    monkeypatch.setattr(c.avis, "ecouter", ecouter)
    monkeypatch.setattr(c.asyncio, "sleep", sleep)

    async def f():
        t = asyncio.create_task(bot.boucle_avis())
        while len(appels) < 6:
            await dormir(.01)
        await dormir(.03)
        assert time.time() - bot.en_ligne < 1               # la veille sait qu'elle marche
        t.cancel()
        await asyncio.gather(*bot.taches)
    asyncio.run(asyncio.wait_for(f(), 5))
    assert ["Achat" in m for m in bot.messages] == [True, False] and "(en partie)" in bot.messages[1]
    assert chaine.lues.count("V") == 1 and chaine.lues[-1] == "V"
    assert appels == [{W}] * 4 + [{W, "nouveau"}] * 2   # une ligne neuve dès que les traders changent
    assert [p for p in pauses if p >= 1] == [5, 10, 20, 1, 1]

    # Son compte a bougé au bloc 2 : Solana vient de le dire, un seul regard suffit. Au bloc 3, il n'a rien dit.
    demandes = []
    monkeypatch.setattr(c, "rpc", lambda methode, *a, **k: demandes.append(a[1]["limit"]) or [])

    async def regarder(bloc):
        await bot.regarder(W, bloc, W)
        await asyncio.gather(*bot.taches)
    asyncio.run(regarder(1))
    assert bot.annonces == {W: 2} and demandes == [4]
    asyncio.run(regarder(2))
    assert len(demandes) == 1 + 40


def test_annonce_inutile(bot, monkeypatch):
    """Des robots citent un wallet cent fois en dix secondes. On ne lit rien de tout ça, et on ne le retient pas sans fin."""
    chaine = Chaine(monkeypatch)
    for n in range(5010):
        bot.annoncer(W, f"ROBOT {n}", 3, True)
    assert asyncio.run(bot.sur_signature(W, "ROBOT 5009")) == "rien"  # la relecture suivante la verra dans la liste
    assert not chaine.lues and not bot.annonces and len(bot.vues) == 5000


def test_bouges(bot, monkeypatch):
    """Une seule question pour tous. La première réponse sert de repère, et un serveur en retard ne compte pas."""
    chaine = Chaine(monkeypatch)
    chaine.ajouter("VIEUX", tx(**ACHAT))
    bouges = lambda: asyncio.run(bot.bouges([W, "autre"]))
    assert bouges() == bouges() == {}
    chaine.ajouter("A", tx(**ACHAT))
    assert bouges() == {W: (1, "dollars", 2), "autre": (1, "dollars", 2)} and bouges() == {}
    chaine.bloc = 1
    assert bouges() == {}
    bot.bloc = bot.bloc[0] - 61, bot.bloc[1]            # toujours « en retard » : c'est l'autre qui s'était trompé
    assert bouges() == {W: (2, "dollars", 1), "autre": (2, "dollars", 1)}
    chaine.bloc = None
    assert bouges() == {W: (1, "dollars", 2), "autre": (1, "dollars", 2)}
    chaine.ajouter("B", tx(**ACHAT))
    assert bouges() == {W: (2, "dollars", 3), "autre": (2, "dollars", 3)} and asyncio.run(bot.bouges([])) == {}

    # Une heure après, Solana ne retrouve plus leurs comptes en dollars : la veille continue avec ceux qu'elle connaît.
    demandes, panne = [], True

    def comptes_dollars(wallet):
        demandes.append(wallet)
        if panne:
            raise c.ErreurApi("code 503")
        return ["dollars"]
    monkeypatch.setattr(c, "comptes_dollars", comptes_dollars)

    async def une_heure_apres():
        bot.comptes = {w: (heure - 3601, liste) for w, (heure, liste) in bot.comptes.items()}
        await bot.bouges([W, "autre", "neuf"])
        await bot.relecture
    asyncio.run(une_heure_apres())
    assert sorted(demandes) == sorted([W, "autre", "neuf"]) and bot.comptes["neuf"][1] == []
    chaine.ajouter("C", tx(**ACHAT))
    assert W in bouges() and bot.comptes[W][1] == ["dollars"] and len(demandes) == 3
    assert 3200 < time.time() - bot.comptes[W][0] < 3400  # on redemandera dans cinq minutes, pas tout de suite
    panne = False
    asyncio.run(une_heure_apres())
    assert len(demandes) == 6 and bot.comptes["neuf"][1] == ["dollars"]


def test_choisir_traders(bot, monkeypatch):
    """Les traders conseillés et ceux que le bot trouve : essayés un peu, gardés s'ils ont encore leurs chances."""
    monkeypatch.setattr(c, "TRADERS_MAX", 3)
    e, jour, bot.depart = bot.p.e, 86400, 0
    noms = lambda: sorted(w[0] for w in bot.traders)
    trouve = lambda l, n, age=0, **k: dict(wallet=l * 44, nom=l, resultat=f"+{n}% par copie, à 11% près (60 coins)",
                                           depuis=time.time() - age * jour, **k)

    def tour():
        bot.messages.clear()
        asyncio.run(bot.choisir_traders())
        return bot.messages

    def copies(lettre, n, parts, compte=e):
        compte["traders"][lettre * 44] = {"copies": n, "gagnantes": 1, "gain": parts / 10, "parts": parts, "carres": n / 2}
    e["selection"]["traders"][0]["resultat"] = "+20% par copie, à 11% près (60 coins)"
    assert ["&lt;Toto&gt;" in m for m in tour()] == [True] and noms() == ["W"]
    assert not tour()                                   # rien de nouveau : pas de message
    e["trouves"] += [trouve("A", 9), trouve("B", 15), trouve("C", 12), trouve("W", 40)]
    assert [c.sans_balises(m) for m in tour()] == [     # seulement ce qui change, et sans répéter toute la liste
        "🔄 Les traders suivis changent\nArrive : 🧪 B : 13% (0 copie)\nArrive : 🧪 C : 4% (0 copie)\n"
        "/traders pour voir toute la liste."]
    lignes = c.sans_balises(bot.annonce_traders()).splitlines()
    assert lignes[1:4] == ["🧪 <Toto> : 58% (0 copie)", "🧪 B : 13% (0 copie)", "🧪 C : 4% (0 copie)"]  # du meilleur au moins bon
    assert "L'essai est réussi à 67%, après 10 copies au moins." in lignes[4]
    assert noms() == ["B", "C", "W"]                    # deux places libres : les deux meilleurs
    assert not tour() and [t["nom"] for t in e["trouves"]] == ["A", "B", "C"]
    assert not bot.p.approuve("B" * 44) and not bot.p.approuve(W)
    e["selection"]["traders"][0]["verifie"] = True
    assert bot.p.approuve(W) and not tour()             # il l'était dès le départ : la liste le montre
    assert "✅ <Toto>" in c.sans_balises(bot.annonce_traders())
    e["annonce"] = [-1, e["annonce"][1]]                # l'annonce telle que l'écrivait la première version
    assert "✅ <Toto> : 58%" in c.sans_balises(tour()[0]) and len(bot.messages) == 1 and not tour()

    copies("B", 14, -7)                                 # il perd : A, qui attendait, prend sa place
    assert "Arrive : 🧪 A : 2% (0 copie)\nLaisse sa place : B\n" in c.sans_balises(tour()[0]) and len(bot.messages) == 1
    assert noms() == ["A", "C", "W"] and [t["nom"] for t in e["trouves"]] == ["A", "B", "C"]
    copies("B", 15, -7)                                 # presque plus aucune chance : écarté
    assert not tour() and [t["nom"] for t in e["trouves"]] == ["A", "C"]
    copies("C", 10, 1.0)
    assert not bot.p.approuve("C" * 44)                 # +10 % sur 10 copies, avec ce passé : c'est trop peu
    e["trouves"][-1]["resultat"] = "+30% par copie, à 14% près (60 coins)"
    assert bot.p.approuve("C" * 44) and "C a réussi son essai</b> : +10% par copie en moyenne, sur 10 copies" in tour()[0]
    assert "maintenant 86% de chances d'être vraiment bon" in bot.messages[0] and "/argent" in bot.messages[0]
    assert len(bot.messages) == 1 and not tour()        # dit une seule fois
    assert "✅ C : 86% (10 copies)" in c.sans_balises(bot.annonce_traders())
    e["reel"]["etat"] = "actif"
    assert "💰 C : 86% (10 copies)" in c.sans_balises(bot.annonce_traders())
    e["reel"]["etat"] = "eteint"
    copies("C", 13, -2)                                 # trois copies perdues de suite : il doit refaire ses preuves
    assert "<b>C</b> n'a plus que 42% de chances d'être vraiment bon : il repasse à l'essai" in tour()[0]
    assert len(bot.messages) == 1 and not tour()
    copies("C", 15, -.1, e["reel"])                     # mais il perd en vrai
    assert len(tour()) == 1 and noms() == ["A", "W"]
    copies("A", 60, 6.0)
    assert not tour()                                   # toujours pas convaincant, mais personne n'attend sa place
    copies("A", 60, -4)
    assert len(tour()) == 1 and noms() == ["W"]
    e["trouves"] += [trouve("D", 9, 15), trouve("E", 9, 13)]
    e["reperes"] = {"E" * 44: {"signature": "s", "trade": time.time() - 9 * jour}, "Z" * 44: {"trade": 0}}
    tour()
    assert noms() == ["E", "W"] and list(e["reperes"]) == ["E" * 44]
    e["trouves"][0]["depuis"] -= 15 * jour
    assert not tour()                                   # son dernier trade a neuf jours
    e["reperes"]["E" * 44]["trade"] -= 6 * jour
    assert len(tour()) == 1 and noms() == ["W"]         # il ne trade plus
    e["trouves"] += [trouve("F", 9, 29, essai=True)]
    e["reperes"]["F" * 44] = {"signature": "s", "trade": time.time()}
    copies("F", 4, 1.0)
    assert len(tour()) == 1 and noms() == ["F", "W"]
    e["trouves"][0]["depuis"] -= 2 * jour
    copies("F", 5, 1.0)
    assert not tour()
    copies("F", 4, 1.0)                                 # il trade, mais on n'arrive presque jamais à le copier
    assert len(tour()) == 1 and noms() == ["W"]

    monkeypatch.setenv("COPIEUR_WALLETS", f"{X}, pas-un-wallet")
    assert f"Arrive : • {X} (ajouté par toi, non vérifié)\n" in c.sans_balises(tour()[0]) and noms() == ["W", "X"]
    assert f"\n• {X} (ajouté par toi, non vérifié)\n" in c.sans_balises(bot.annonce_traders())

    bot.chercheur = types.SimpleNamespace(e={"etudies": 1234, "espoirs": {}})
    assert bot.annonce_traders().endswith(f"jour et nuit (déjà étudiés : {c.milliers(1234)}).")
    bot.chercheur.e["espoirs"][X] = [0, "x"]
    assert bot.annonce_traders().endswith(f" : {c.milliers(1234)}, prometteurs à revoir : 1).")


def test_trouve_puis_recale(bot):
    """Le bot l'avait trouvé, mais une vérification plus poussée l'a recalé : il laisse sa place. Le coin déjà acheté
    comme lui est suivi jusqu'à la vente."""
    bot.p.e["trouves"] = [dict(wallet=X, nom="x", resultat="+25% par copie, à 9% près (60 coins)", depuis=time.time())]
    asyncio.run(bot.choisir_traders())
    assert bot.traders == {W, X}
    bot.p.acheter("m1", "UN", X, 10**6)
    bot.p.sauver()
    c.TRADERS.write_text(json.dumps({**json.loads(c.TRADERS.read_text()), "recales": [X]}))
    bot.p = c.Portefeuille(bot.p.fichier)
    asyncio.run(bot.choisir_traders())
    assert bot.traders == {W} and bot.p.e["trouves"] == [] and X in bot.wallets()


def test_second_wallet_deja_trouve(bot, monkeypatch):
    """Le bot essayait déjà ce wallet, comme un autre trader : on apprend qu'il est au premier, et il rejoint son essai."""
    e = bot.p.e
    e["trouves"] = [dict(wallet=X, nom="X", resultat="+20% par copie, à 11% près (60 coins)", depuis=time.time())]
    asyncio.run(bot.choisir_traders())
    assert bot.traders == {W, X}
    jouer_comme(bot, monkeypatch, X, tx(**ACHAT))
    e["selection"]["traders"][0].update(aussi=[X], souple=True)
    asyncio.run(bot.choisir_traders())
    assert bot.traders == {W} and not e["trouves"] and bot.wallets() == {W, X} and bot.p.souple(X)
    jouer_comme(bot, monkeypatch, X, tx(1, 10**6, 0))   # le coin acheté comme lui est vendu quand même
    assert not bot.p.positions and list(e["traders"]) == [W]
    e["traders"][W] = {"copies": 12, "gagnantes": 9, "gain": .1, "parts": 1., "carres": 7.}
    e["selection"]["traders"][0]["resultat"] = "+20% par copie, à 11% près (100 coins)"
    assert bot.p.chances(X) == bot.p.chances(W) and .6 < bot.p.chances(W) < c.CHANCE_REEL
    for prouves in [], [W]:                             # tout juste sous la limite : il faut avoir déjà été approuvé
        e["annonce"] = [0, [W], prouves]
        assert bot.p.approuve(W) == bot.p.approuve(X) == bool(prouves)


def test_les_meilleurs_places(bot, monkeypatch):
    """Les places vont à ceux qui ont le plus de chances d'être bons. Un trader conseillé qui s'endort laisse la sienne."""
    monkeypatch.setattr(c, "TRADERS_MAX", 2)
    e, resultat = bot.p.e, "+{}% par copie, à 11% près (60 coins)".format
    e["selection"]["traders"] = [dict(wallet=l * 44, nom=l, resultat=resultat(n)) for l, n in (("M", 10), ("W", 25))]

    def noms():
        asyncio.run(bot.choisir_traders())
        return "".join(sorted(w[0] for w in bot.traders))
    assert noms() == "MW"
    e["trouves"] = [dict(wallet="A" * 44, nom="A", resultat=resultat(11), depuis=time.time())]
    assert noms() == "MW" and not e["trouves"][0].get("essai")  # à peine meilleur que M : il attend
    bot.p.acheter("m1", "UN", "M" * 44, 10**6)
    e["trouves"] += [dict(wallet="B" * 44, nom="B", resultat=resultat(20), depuis=time.time())]
    assert noms() == "BW" and "M" * 44 in bot.wallets()  # nettement meilleur : il prend sa place, mais M sera suivi
    assert noms() == "BW" and e["trouves"][1]["essai"]   # jusqu'à la vente du coin acheté comme lui
    e["traders"]["B" * 44] = {"copies": 14, "gagnantes": 0, "gain": -1.0, "parts": -7.0, "carres": 6.0}
    assert noms() == "AW" and bot.p.nom("B" * 44) == "B"  # A, qui attendait, a maintenant plus de chances que lui
    assert [t["essai"] for t in e["trouves"]] == [True, False]

    e["reperes"]["W" * 44] = {"signature": "s", "heure": time.time(), "trade": time.time() - 15 * 86400}
    assert noms() == "AW"                               # tout juste démarré : on ne sait pas s'il dort
    bot.depart = 0
    assert noms() == "AM" and noms() == "AM" and e["endormis"] == ["W" * 44]
    liste = c.TRADERS.read_text()
    monkeypatch.setattr(c, "TRADERS", bot.p.fichier.with_name("liste.json"))
    c.TRADERS.write_text(json.dumps({**json.loads(liste), "date": time.time()}))
    bot.p.sauver()
    assert c.Portefeuille(bot.p.fichier).e["endormis"] == []  # une nouvelle liste : il a été revérifié


def test_trader_silencieux(bot, monkeypatch):
    """Un trader qui s'arrête reçoit encore des publicités : il laisse quand même sa place, à son nouveau wallet."""
    e, fiche, jour = bot.p.e, bot.p.e["selection"]["traders"][0], 86400
    chaine, vieux = Chaine(monkeypatch), time.time() - 15 * jour
    chaine.ajouter("VIEUX", tx(**ACHAT))
    asyncio.run(bot.rattraper(W))
    repere = e["reperes"][W]
    assert repere["trade"] > time.time() - 60           # on vient de le choisir
    repere.update(heure=vieux, trade=vieux)
    for n in range(c.RELECTURE_MAX + 1):
        chaine.ajouter(f"PUB {n}", tx(sol=0, avant=5, apres=5))
    asyncio.run(bot.rattraper(W))
    assert repere["heure"] > vieux + jour and repere["trade"] == vieux
    assert bot.personnes() == []                        # on ne connaît pas son compte d'échange
    fiche.update(echange="E" * 44, depots=[])
    bot.p.recales, e["traders"]["P" * 44] = {"R" * 44}, {"copies": 15, "gagnantes": 0, "gain": -1, "parts": -12., "carres": 10.}
    assert bot.personnes() == [(fiche, vieux, {W, "R" * 44, "P" * 44})]  # sans les recalés, ni ceux qui font perdre
    e["reperes"], bot.p.recales = {}, set()
    assert bot.personnes() == []                        # pas encore suivi : on ne sait rien
    e["reperes"] = {W: repere}
    chaine.ajouter("ACHAT", tx(**ACHAT))
    asyncio.run(bot.rattraper(W))
    assert repere["trade"] == chaine.txs["ACHAT"]["blockTime"] == bot.personnes()[0][1]  # le revoilà
    repere["trade"] = vieux

    bot.depart = 0
    asyncio.run(bot.choisir_traders())
    assert not bot.traders and e["endormis"] == [W]     # quinze jours sans trade : il dort
    del e["traders"]["P" * 44]
    (derniere, heure, wallets), = bot.personnes()       # mais on cherche toujours son nouveau wallet
    assert (derniere, wallets) == (fiche, {W}) and heure == pytest.approx(time.time() - c.SOMMEIL_J * jour, abs=9)
    e["traders"][W] = {"copies": 12, "gagnantes": 9, "gain": .5, "parts": 5., "carres": 7.}
    trouves = iter([{**fiche, "wallet": X, "nom": "Suite", "depuis": time.time()},      # le voilà
                    dict(wallet=M, nom="Un autre", resultat="+9%", depuis=time.time()),
                    dict(wallet=M, nom="Le même", resultat="+9%", depuis=time.time())])  # on en sait plus sur lui

    def tour():
        try:
            return next(trouves)
        except StopIteration:
            raise KeyboardInterrupt from None
    bot.chercheur = types.SimpleNamespace(tour=tour, e={"etudies": 1, "espoirs": {}})
    bot.messages.clear()
    with pytest.raises(KeyboardInterrupt):
        asyncio.run(bot.boucle_recherche())
    assert fiche["aussi"] == [X] and [t["nom"] for t in e["trouves"]] == ["Le même"]
    assert bot.personnes()[0][1] == pytest.approx(time.time(), abs=9)
    assert len(bot.messages) == 1 and "&lt;Toto&gt; a un nouveau wallet" in bot.messages[0]
    asyncio.run(bot.choisir_traders())
    assert W in bot.traders and X in bot.wallets() and not e["endormis"] and bot.p.copies(X)[0] == 12  # l'essai continue
    assert {"trade", "heure"} <= set(e["reperes"].setdefault(X, {"signature": "", "heure": 1, "trade": 1}))
    fiche["depuis"] = time.time() - 20 * jour
    asyncio.run(bot.choisir_traders())
    assert W not in bot.traders                         # ses deux wallets dorment
    e["endormis"], e["reperes"][X] = [], {"signature": "", "heure": time.time(), "trade": time.time() - 5 * jour}
    asyncio.run(bot.choisir_traders())
    assert W in bot.traders                             # le second suffit à le garder
    assert bot.personnes() == [(fiche, e["reperes"][X]["trade"], {W, X})]

    avant = dict(fiche)                                 # un wallet abandonné depuis plus d'un mois ne sert plus à rien
    for jours, attendu in (c.DUREE_MAX_J - 1, [M, X]), (c.DUREE_MAX_J + 1, [M]):
        e["reperes"][X]["trade"], fiche["aussi"] = time.time() - jours * jour, [X, "Z" * 44]
        assert bot.p.ajouter({**fiche, "wallet": M}) and fiche["aussi"] == attendu + ["Z" * 44]  # Z : jamais suivi
    fiche.clear()
    fiche.update(avant)

    liste = json.loads(c.TRADERS.read_text())           # une nouvelle liste garde les wallets trouvés, sauf un recalé
    toto = liste["marche"][0]
    for n, (aussi, recales, attendu) in enumerate((([], [], [X]), ([M], [], [M, X]), ([M], [X], [M]))):
        c.TRADERS.write_text(json.dumps({**liste, "date": n + 1, "marche": [{**toto, "aussi": aussi}], "recales": recales}))
        bot.p.sauver()
        assert c.Portefeuille(bot.p.fichier).e["selection"]["traders"][0]["aussi"] == attendu
    e["reperes"] = {X: {"signature": "", "heure": 5}}   # noté par une version plus ancienne du bot
    bot.p.sauver()
    assert c.Portefeuille(bot.p.fichier).e["reperes"][X]["trade"] == 5


def test_pas_tous_sur_les_memes_coins(bot, monkeypatch):
    """Les traders « souples » achètent les mêmes coins : une partie des places seulement, sauf si d'autres restent vides."""
    monkeypatch.setattr(c, "TRADERS_MAX", 4)
    monkeypatch.setattr(c, "SOUPLES_MAX", 2)
    e = bot.p.e
    fiche = lambda l, n, **k: dict(wallet=l * 44, nom=l, resultat=f"+{n}% par copie, à 11% près (60 coins)", **k)
    e["selection"]["traders"] = [fiche(l, n, souple=True) for l, n in (("A", 22), ("B", 16), ("C", 15))]

    def noms():
        asyncio.run(bot.choisir_traders())
        return "".join(sorted(w[0] for w in bot.traders))
    assert noms() == "ABC"                              # une place reste vide : C la garde
    e["trouves"] = [fiche(l, n, depuis=time.time()) for l, n in (("M", 12), ("N", 11))]
    assert noms() == "ABMN"                             # C a plus de chances que M et N, mais il fait comme A et B
    e["trouves"].append(fiche("D", 25, depuis=time.time(), souple=True))
    assert noms() == "ADMN" and [t.get("essai") for t in e["trouves"]] == [True] * 3  # D prend la place de B, pas celle de N


def test_vraiment_bon(bot):
    """Le passé d'un trader et son essai comptent ensemble : un coup de chance ne suffit pas pour du vrai argent."""
    toto, passe = bot.p.e["selection"]["traders"][0], c.lire_resultat("+27% par copie, à 18% près (55 coins, très risqués)")
    assert passe == pytest.approx((55, 14.85, 40.45), rel=.001) and c.lire_resultat("+9%") == (0, 0, 0)
    assert sum(c.NIVEAUX.values()) == pytest.approx(1)
    assert c.chances(0, 0, 0) == pytest.approx(c.BONS, rel=.1)     # on ne sait rien de lui
    assert c.chances(*passe) == pytest.approx(.18, abs=.01)
    assert c.chances(55, 14.85, 100) < c.chances(*passe) < c.chances(110, 29.7, 80.9)  # moins régulier, puis mieux connu
    assert c.chances(1000, 80, 300) > .98 and c.chances(1000, -50, 300) < .01          # on sait presque tout
    assert c.chances(5000, 9000, 18000) == 1 and c.chances(5000, -4900, 4850) == 0
    toto["resultat"] = "+18% par copie, à 8% près (159 coins)"                         # mais on ne promet jamais 100 %
    assert c.chances(*c.lire_resultat(toto["resultat"])) > .97 and bot.p.chances(W) == .95 and "95% (0 copie)" in bot.ligne(W)

    def approuve(resultat, copies, somme):
        toto["resultat"] = resultat
        bot.p.e["traders"][W] = {"copies": copies, "parts": somme, "carres": copies / 2}
        return bot.p.approuve(W)
    bon, moyen = "+20% par copie, à 11% près (100 coins)", "+6% par copie, à 14% près (110 coins)"
    assert approuve(bon, 10, 2) and not approuve(bon, 9, 5) and not approuve(bon, 10, .5) and not approuve(bon, 10, -.1)
    assert not approuve(moyen, 10, 3) and not approuve(moyen, 40, 8) and approuve(moyen, 60, 27)
    bot.p.e["annonce"] = [0, [W], [W]]                  # déjà approuvé : il le reste tant qu'il garde de bonnes chances
    assert approuve(bon, 10, .5) and not approuve(moyen, 40, 8)
    assert not bot.p.ecartes()
    approuve(moyen, 14, -5)
    assert not bot.p.ecartes()
    approuve(moyen, 15, -5)
    assert bot.p.ecartes() == {W}


def test_mode(bot, monkeypatch, tmp_path):
    """Chaque mode a ses traders ; une liste plus récente que celle en mémoire passe devant."""
    etat = tmp_path / "commun" / "copieur.json"

    def tour(mode):
        b = c.Copieur(c.Portefeuille(etat, mode))
        b.dire = bot.dire
        bot.messages.clear()
        asyncio.run(b.choisir_traders())
        return b.p.fiches()[0]["resultat"], len(bot.messages)
    assert [tour(m) for m in ("marche", "marche", "passage")] == [("+9%", 1), ("+9%", 0), ("+8%", 0)]
    titi = {"wallet": X, "nom": "Titi", "resultat": "+7%"}
    c.TRADERS.write_text(json.dumps({"date": time.time() + 9, "marche": [], "passage": [titi]}))
    assert tour("passage") == ("+7%", 1) and "Titi" in bot.messages[0]


def test_nouvelle_version(bot, monkeypatch):
    """L'ancien script de mise à jour ne surveille pas tous les fichiers : le bot redémarre tout seul."""
    class Redemarre(BaseException):
        pass
    demandes = []

    def execv(python, arguments):
        demandes.append(arguments)
        raise Redemarre

    async def sans_attendre(s):
        tours.append(s)
        if len(tours) == 2:
            bot.version = "ancienne"
        if len(tours) == 4:
            bot.ordres = 0
    tours, bot.ordres = [], 1
    monkeypatch.setattr(c.os, "execv", execv)
    monkeypatch.setattr(c.asyncio, "sleep", sans_attendre)
    with pytest.raises(Redemarre):
        asyncio.run(bot.boucle_traders())
    assert len(tours) == 4 and len(demandes) == 1       # jamais pendant un ordre


def test_bilan_du_jour(bot, monkeypatch):
    """Un message par jour où il s'est passé quelque chose, sinon un par semaine."""
    def matin(jour):
        bot.messages.clear()
        monkeypatch.setattr(c.time, "gmtime", lambda *a: time.struct_time((2027, 1, jour, 0, 9, 0, (jour + 3) % 7, jour, 0)))
        asyncio.run(bot.bilan_du_jour())
        return len(bot.messages)
    assert [matin(j) for j in (5, 6, 11, 11, 12)] == [0, 0, 1, 1 - 1, 0]  # le 11 janvier 2027 est un lundi
    jouer(bot, monkeypatch, tx(**ACHAT))
    assert matin(12) == 0 and matin(13) == 1 and "Copies en cours : 1" in bot.messages[0]
    assert matin(14) == 0


def test_dire(tmp_path, monkeypatch, capsys):
    """Le bot doit savoir si son message est arrivé, sans jamais écrire le token dans le journal."""
    envoyes, b = [], c.Copieur(c.Portefeuille(tmp_path / "etat" / "copieur.json"))
    monkeypatch.setattr(c.radar, "envoyer", lambda texte, silence: envoyes.append((texte, silence)))
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    assert asyncio.run(b.dire("un")) is True and not envoyes  # sans Telegram : journal seulement
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "colle-ton-token-ici")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "5550001")
    assert asyncio.run(b.dire("deux")) is False and not envoyes
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456789:" + "A" * 35)
    assert asyncio.run(b.dire("<b>trois</b>")) is True and envoyes == [("<b>trois</b>", False)]
    assert asyncio.run(b.dire("fictif", silence=True)) is True and envoyes[1:] == [("fictif", True)]

    def refuse(texte, silence):
        raise c.radar.ErreurTelegram("Telegram ne reconnaît pas ce token (code 401).")
    monkeypatch.setattr(c.radar, "envoyer", refuse)
    assert asyncio.run(b.dire("quatre")) is False
    journal = capsys.readouterr().out
    assert all(m in journal for m in ("un", "deux", "trois", "quatre", "ne ressemble pas", "code 401"))
    assert "AAAA" not in journal


def test_verifier(monkeypatch, capsys):
    """Le résultat part sur Telegram même quand un service est en panne : sans terminal, c'est le seul moyen."""
    envoyes, heure = [], [time.time()]
    monkeypatch.setattr(c, "coter", lambda *a: 5)
    monkeypatch.setattr(c, "rpc", lambda *a: [{"blockTime": heure[0]}] if heure[0] else [])
    monkeypatch.setattr(c.radar, "envoyer", envoyes.append)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456789:" + "A" * 35)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "5550001")
    assert c.verifier() is True and envoyes[0].count("✅") == 3
    heure[0] -= 9999
    assert c.verifier() is True and "rien depuis une heure" in envoyes[1]
    heure[0] = 0
    assert c.verifier() is False and "❌ fomo (recherche de traders)" in envoyes[2]
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    with pytest.raises(c.radar.ErreurTelegram):
        c.verifier()
    assert len(envoyes) == 3 and "AAAA" not in capsys.readouterr().out
