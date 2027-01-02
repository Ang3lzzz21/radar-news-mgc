# Reunit la semaine de l'archive (depart3.py) et ce que la copie du serveur a note en direct (copies et payeurs), puis ecrit le depart du vrai serveur (listes/carnet.xz).
#   python fusion3.py ARCHIVE.npz DOSSIER_ETAT SORTIE.xz   env NMIN=3 TMIN=0.5 : personnes dont on garde les copies ; LIER=5 VIEUX=5 : copies a partir desquelles on garde la cle des autres wallets ; RELAIS=20 RELAIS2=3 : comptes payeurs par personne
import sys, os, json, lzma, time, sqlite3, collections, numpy as np; from pathlib import Path; sys.dont_write_bytecode = True; sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[2])); import carnet as k
arch, etat, sortie = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]); env = lambda n, d: float(os.environ.get(n, d)); t0 = time.time(); Z = np.load(arch); A = {x: Z[x] for x in Z.files}; fin = int(A["bloc"])
b = sqlite3.connect(f"file:{etat / 'carnet.db'}?mode=ro", uri=True, timeout=10); bloc = b.execute("SELECT valeur FROM notes WHERE nom='bloc'").fetchone()[0]; L = np.array(b.execute("SELECT wallet, coin, debut, fin, CAST(ROUND(gain * 1000) AS INT) FROM copies WHERE debut > ? ORDER BY debut", (fin,)).fetchall(), "i8").reshape(-1, 5)
debuts = k.lire_debuts(etat); d = np.r_[fin, L[:, 2]]; tr = np.flatnonzero(np.diff(d) > 2000); print(f"archive jusqu'au bloc {fin} : {len(A['c_w'])} copies ; direct : {len(L)} copies jusqu'au bloc {bloc} ; trous (h) {[round((d[i + 1] - d[i]) * .2165 / 3600, 1) for i in tr][:8]} ; {len(debuts)} comptes etudies en direct", flush=True)
# tous les wallets, et la personne de chacun
wc, ix = np.unique(np.r_[A["w_cle"], L[:, 0]], return_inverse=True); na = len(A["w_cle"]); np_ = int(A["w_pers"].max()) + 1; pers = np.full(len(wc), -1, "i8"); pers[ix[:na]] = A["w_pers"]; seul = np.flatnonzero(pers < 0); pers[seul] = np_ + np.arange(len(seul)); nb = np_ + len(seul); connu = np.zeros(len(wc), bool); connu[ix[:na]] = True
o = np.argsort(A["r_cle"], kind="stable"); rc, rp, rq, rt, rpaie, radr = A["r_cle"][o], A["r_pers"][o], A["r_quand"][o], A["r_trade"][o], A["r_paie"][o], A["r_adr"][o]; chef = {}; plus = {}                # comptes payeurs de l'archive
def trouver(x):
    while chef.setdefault(x, x) != x: chef[x] = chef[chef[x]]; x = chef[x]
    return x
def place(c):
    global nb
    i = np.searchsorted(wc, c)
    if i < len(wc) and wc[i] == c: return int(pers[i])
    i = np.searchsorted(rc, c)
    if i < len(rc) and rc[i] == c: return int(rp[i])
    if c not in plus: plus[c] = nb; nb += 1
    return plus[c]
guichets = {k.cle(x) for x, _, q in debuts if q < 0}; plat = {*A["plat"].tolist()} | guichets; paie = collections.Counter(k.cle(q) for _, q, _ in debuts if q); lus = set()
for x, q, dep in debuts:
    x = k.cle(x); lus.add(x); i = np.searchsorted(wc, x); 
    if i < len(wc) and wc[i] == x: connu[i] = True
    if q and (q := k.cle(q)) not in plat and paie[q] <= k.PAYES_MAX: chef[trouver(place(x))] = trouver(place(q))
racine = np.arange(nb); [racine.__setitem__(x, trouver(x)) for x in [*chef]]; pers = racine[pers]; rp = racine[rp]; plus = {c: int(racine[p]) for c, p in plus.items()}
# toutes les copies de la semaine
C = np.concatenate([np.c_[ix[:na][A["c_w"]], A["c_coin"], A["c_debut"].astype("i8"), A["c_fin"].astype("i8"), A["c_gain"].astype("i8")], np.c_[ix[na:], L[:, 1:]]]); C = C[C[:, 2] >= bloc - k.SEMAINE]; C = C[np.argsort(C[:, 2], kind="stable")]; w, co, g = C[:, 0], C[:, 1], C[:, 4] / 1000; p = pers[w]
def premier(a, b): o = np.lexsort((np.arange(len(a)), b, a)); r = np.ones(len(a), bool); r[1:] = (a[o][1:] != a[o][:-1]) | (b[o][1:] != b[o][:-1]); y = np.zeros(len(a), bool); y[o[r]] = True; return y
un = premier(w, co); C, w, co, g, p = C[un], w[un], co[un], g[un], p[un]; pr = premier(p, co); dernier = np.zeros(len(w), bool); dernier[len(w) - 1 - np.unique(w[::-1], return_index=True)[1]] = True
n = np.bincount(p[pr], minlength=nb); s, q = np.bincount(p[pr], g[pr], nb), np.bincount(p[pr], g[pr] ** 2, nb); m = s / np.maximum(n, 1); t = m * np.sqrt(n) / np.sqrt(np.maximum(q / np.maximum(n, 1) - m * m, 0) + .05); nw = np.bincount(np.unique(w), minlength=0); act = np.unique(w); nwp = np.bincount(pers[act], minlength=nb); ncw = np.bincount(w, minlength=len(wc))
bonnes = [(round(t[x], 2), int(n[x]), round(m[x], 3), int(nwp[x])) for x in np.flatnonzero((n >= k.COPIES_MIN) & (n <= k.COPIES_MAX) & (nwp <= k.WALLETS_MAX) & (t >= np.where(nwp > 1, k.NOTE_MIN, k.NOTE_SEUL)))]; bonnes.sort(key=lambda x: -x[0])
garde = (n >= env("NMIN", 3)) & (t >= env("TMIN", .5)) & (n <= k.COPIES_MAX) & (nwp <= k.WALLETS_MAX); kc = garde[p] & (pr | dernier); W = np.unique(w[kc]); W = W[np.argsort(pers[W], kind="stable")]; rang = np.full(len(wc), -1); rang[W] = np.arange(len(W))
# ce qu'on sait des liens : les personnes gardees (avec leurs comptes payeurs), puis les cles des autres wallets actifs et de ceux qui les paient
autre = np.zeros(nb, bool); z = act[(ncw[act] >= env("LIER", 5)) & connu[act] & ~garde[pers[act]]]; autre[pers[z]] = True; G = collections.defaultdict(list)
for x in W[connu[W]].tolist(): G[int(pers[x])].append(int(rang[x]))
for x in z.tolist(): G[int(pers[x])].append(int(wc[x]))
# personnes gardees : tous leurs autres comptes, ceux qui ont deja trade d'abord, puis les plus recents ; les autres : ceux qui les paient
o = np.lexsort((-rq, ~rt, rp)); o = o[garde[rp[o]]]; rg = np.arange(len(o)) - np.searchsorted(rp[o], rp[o]); o1 = o[rg < env("RELAIS", 30)]; o = np.lexsort((-rq, rp)); o = o[autre[rp[o]] & rpaie[o] & ~rt[o]]; rg = np.arange(len(o)) - np.searchsorted(rp[o], rp[o]); o2 = o[rg < env("RELAIS2", 3)]
noms = {k.cle(x): x for d in debuts for x in d[:2] if x}; connues = np.array([bytes(x) != bytes(32) for x in radr[o1]]) if len(o1) else np.zeros(0, bool); suite = []                 # leurs adresses, quand on les connait
def place_de(c, adresse=None):
    if adresse is None: return c
    suite.append(adresse); return len(W) + len(suite) - 1
for i, a_ in zip(o1.tolist(), connues.tolist()): c = int(rc[i]); G[int(rp[i])].append(place_de(c, noms.get(c) or (k.adresse(bytes(radr[i])) if a_ else None)))
for i in o2.tolist(): G[int(rp[i])].append(int(rc[i]))
for c, x in plus.items():
    if c in lus and (garde[x] or autre[x]): G[x].append(place_de(c, noms.get(c)) if garde[x] else c)
print("comptes relies aux personnes gardees :", len(o1), "dont adresse connue", int(connues.sum()), "; des autres :", len(o2), "; adresses ajoutees", len(suite))
P = [G[x] for x in sorted(G, key=lambda x: (not garde[x], G[x][0]))]; coins = np.unique(co[kc]); ad = dict(zip(A["w_cle"].tolist(), A["w_adr"])); vus = dict(b.execute("SELECT cle, adresse FROM adresses")); nom = lambda c: vus.get(c) or k.adresse(bytes(ad[c]))
D = {"bloc": bloc, "wallets": [nom(c) for c in wc[W].tolist()] + suite, "personnes": P, "plateformes": sorted(plat), "coins": coins.tolist(), "copies": sorted(zip(rang[w[kc]].tolist(), np.searchsorted(coins, co[kc]).tolist(), C[kc, 2].tolist(), (C[kc, 3] - C[kc, 2]).tolist(), C[kc, 4].tolist()), key=lambda x: (x[0], x[2]))}
brut = json.dumps(D, separators=(",", ":")).encode(); x = lzma.compress(brut, preset=9 | lzma.PRESET_EXTREME); sortie.write_bytes(x); print(f"{int(garde.sum())} personnes avec {len(W)} wallets et {len(D['copies'])} copies ; {int(autre.sum())} autres personnes ; {sum(map(len, P))} comptes connus, {len(coins)} coins, {len(plat)} plateformes ; {len(brut)} -> {len(x)} octets ; {time.time() - t0:.0f} s", flush=True)
for y in D: y != "bloc" and print("  ", y, len(lzma.compress(json.dumps(D[y], separators=(",", ":")).encode(), preset=6)))
v = k.Carnet(":memory:"); t1 = time.time(); v.commencer(sortie); t2 = time.time(); bons, a = v.bons(); print(len(bons), "bonnes personnes :", [(*x[:3], len(x[3]), x[3][0][:10]) for x in bons]); moi = [(*x[:3], len(x[3])) for x in bons]; [print("  difference", x, y) for x, y in zip(sorted(moi), sorted(bonnes)) if x != y][:10]; print("memes que sans tri :", sorted(moi) == sorted(bonnes), len(bonnes), "; a chercher :", len(a), f"; charge en {t2 - t1:.1f} s, liste refaite en {time.time() - t2:.1f} s")
