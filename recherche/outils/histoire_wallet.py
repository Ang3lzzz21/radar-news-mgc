# Pour chaque wallet et chaque jour d'archive : nombre de copies (premier achat du coin) et somme des gains.   python histoire_wallet.py SORTIE.npz BLOC:E1-E2 ...
import sys; sys.path.insert(0, "outils"); from analyse import *; from analyse import garde as g0; import time
t0 = time.time(); L = []
for x in sys.argv[2:]:
    f, r = x.split(":"); a, b_ = map(int, r.split("-")); X = np.memmap(f + "_pos.bin", dtype=P, mode="r")
    for i in range(0, len(X), 2_000_000):
        Y = X[i:i + 2_000_000]; e = Y["s0"] // 432000; k = (e >= a) & (e <= b_) & g0(Y) & np.isin(Y["kind"], (1, 2)); Y = Y[k]; L.append((Y["user"].copy(), Y["mint"].copy(), Y["s0"].copy(), np.clip(np.nan_to_num(Y["g4b"]), -1, 2).astype("f4") + .03))
u, m, s, g = [np.concatenate([x[i] for x in L]) for i in range(4)]; del L; o = np.lexsort((s, m, u)); u, m, s, g = u[o], m[o], s[o], g[o]; k = np.ones(len(u), bool); k[1:] = (u[1:] != u[:-1]) | (m[1:] != m[:-1]); u, s, g = u[k], s[k], g[k].astype("f8"); e = s // 432000; o = np.lexsort((e, u)); u, e, g = u[o], e[o], g[o]; d = np.flatnonzero(np.r_[True, (u[1:] != u[:-1]) | (e[1:] != e[:-1])]); n = np.diff(np.r_[d, len(u)]); S = np.add.reduceat(g, d); S2 = np.add.reduceat(g * g, d); np.savez(sys.argv[1], u=u[d], e=e[d], n=n, S=S, S2=S2); print(len(d), "lignes", f"{time.time() - t0:.0f} s")
