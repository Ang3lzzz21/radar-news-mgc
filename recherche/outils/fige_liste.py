# Fige une liste de personnes choisies sur les jours DEJA lus, avant de voir les autres jours.  python fige_liste.py SORTIE.json EPOQUES -- FICHIER...
import sys, os, time, json; sys.path.insert(0, "outils"); from analyse import *; from fiche import b58
from scipy.sparse import coo_matrix; from scipy.sparse.csgraph import connected_components
REGLES = {"ses ventes": None, "1 min": 0, "5 min": 1, "30 min": 2, "3 h": 3, "+50/-30": 7, "+100/-40": 8, "+200/-50": 9, "suivi": 10}
def gains(X, S): return {n: np.minimum(np.nan_to_num((X["g4"] if j is None else S[:, j]).astype("f8"), nan=-1), 2) + .03 for n, j in REGLES.items()}      # + 3 points : vrais frais
def personnes(us, F):
    L = []
    for f in F:
        z = np.load(f + "_pers.npz"); ok = (z["taille"] > 1) & (z["taille"] <= 60); u, p = z["u"][ok], z["p"][ok]; o = np.argsort(p, kind="stable"); u, p = u[o], p[o]; m = p[1:] == p[:-1]; L.append(np.stack([u[:-1][m], u[1:][m]], 1))
    E = np.concatenate(L); n_, inv = np.unique(np.concatenate([us, E.ravel()]), return_inverse=True); e = inv[len(us):].reshape(-1, 2); _, lab = connected_components(coo_matrix((np.ones(len(e), "i1"), (e[:, 0], e[:, 1])), shape=(len(n_), len(n_))), directed=False); return n_, lab
if __name__ == "__main__":
    out = sys.argv[1]; k = sys.argv.index("--"); eps, F = sys.argv[2:k], sys.argv[k + 1:]; X, S = charge(F, sorties=True); R = gains(X, S); del S; n_, lab = personnes(np.unique(X["user"]), F); qui = lab[np.searchsorted(n_, X["user"])]
    o = np.lexsort((X["s0"], X["mint"], qui)); p = np.ones(len(o), bool); p[1:] = (qui[o][1:] != qui[o][:-1]) | (X["mint"][o][1:] != X["mint"][o][:-1]); o = o[p]; X, qui = X[o], qui[o]; R = {n: v[o] for n, v in R.items()}
    nu = int(qui.max()) + 1; N = np.bincount(qui, minlength=nu); jour = X["s0"] // 399076; J = len(np.unique(jour)); bloc = np.searchsorted(np.array([int(e) for e in sorted(eps)]) * 432000, X["s0"], side="right"); gros = np.flatnonzero(np.diff([int(e) for e in sorted(eps)]) > 1); per = np.zeros(len(X), int)
    for g_ in gros: per += bloc > g_ + 1
    ku, ka = adresses(eps, F[0].rsplit("/", 1)[0]); wal = {}
    ordre = np.argsort(lab, kind="stable"); dl = np.searchsorted(lab[ordre], np.arange(nu + 1)); L = []
    for n, g in R.items():
        s, q = np.bincount(qui, weights=g, minlength=nu), np.bincount(qui, weights=g * g, minlength=nu); m = s / np.maximum(N, 1); t = m * np.sqrt(N) / np.sqrt(np.maximum(q / np.maximum(N, 1) - m * m, 0) + .05); ok = (N >= 6) & (N / J <= 40) & (m > 0)
        for a in range(per.max() + 1): z = per == a; na = np.bincount(qui[z], minlength=nu); sa = np.bincount(qui[z], weights=g[z], minlength=nu); ok &= (na < 3) | (sa > 0)
        c_ = np.zeros(nu); c_[ok] = chances(N[ok], s[ok], q[ok]) / np.maximum(1, N[ok] / J) ** 1.5; w = np.flatnonzero(ok); w1 = w[np.argsort(-t[w])][:400]; w2 = w[np.argsort(-c_[w])][:400]
        for x in np.union1d(w1, w2): L.append(dict(p=int(x), regle=n, n=int(N[x]), m=round(float(m[x]), 3), t=round(float(t[x]), 2), chance=float(c_[x])))
    connus = np.isin(n_, np.unique(X["user"]))
    for d in L:
        x = d["p"]
        if x not in wal: i_ = ordre[dl[x]:dl[x + 1]]; wal[x] = [int(u) for u in n_[i_[connus[i_]]]][:80]
    ad = {}
    for x, us in wal.items(): j = np.searchsorted(ku, np.array(us, "u8")); ad[x] = b58(ka[j[0]])
    json.dump(dict(eps=sorted(eps), fait=time.time(), liste=L, wallets={str(k): v for k, v in wal.items()}, adresse={str(k): v for k, v in ad.items()}), open(out, "w")); print(len(L), "choix,", len(wal), "personnes ; par regle :", {n: sum(d["regle"] == n for d in L) for n in REGLES})
