# Outils d'analyse des positions jugees : types, chances du bot, classements
import numpy as np, sys, os; sys.dont_write_bytecode = True; sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[2])); import copieur as c
P = np.dtype([("user", "<u8"), ("mint", "<u8"), ("s0", "<u4"), ("s1", "<u4"), ("mise", "<f4"), ("rendu", "<f4"), ("g4", "<f4"), ("g10", "<f4"), ("saut", "<f4"), ("liq", "<f4"), ("prix", "<f4"), ("ouvert", "<f4"), ("age", "<f4"), ("g4b", "<f4"), ("na", "u1"), ("nv", "u1"), ("rang", "u1"), ("kind", "u1"), ("fl", "<u2"), ("pad", "<u2")])
T = np.dtype([("mint", "<u8"), ("user", "<u8"), ("slot", "<u4"), ("tx", "<u2"), ("fl", "<u2"), ("prix", "<f4"), ("liq", "<f4"), ("base", "<f4"), ("quote", "<f4")])
NV = np.array(list(c.NIVEAUX)); PT = np.array(list(c.NIVEAUX.values()))
def chances(n, s, q):
    """comme copieur.chances, pour des tableaux"""
    n, s, q = (np.asarray(x, float) for x in (n, s, q)); r = np.zeros(len(n))
    for a in range(0, len(n), 200000):
        z = slice(a, a + 200000); m = s[z] / n[z]; v = (q[z] - s[z] * m + 20 * (.26 + .17 * m)) / (n[z] + 20); m = np.clip(m, NV.min(), NV.max()); p = PT[None] * np.exp(-n[z][:, None] * (m[:, None] - NV[None]) ** 2 / (2 * v[:, None])); r[z] = p[:, NV > c.GAIN_BON].sum(1) / p.sum(1)
    return r
heure = lambda s: 1798656574 + (np.asarray(s, "f8") - 487900000) * .2165
def adresses(eps, d="dec"):
    k = np.concatenate([np.fromfile(f"{d}/e{e}_k.bin", "u1").reshape(-1, 32) for e in eps]); q = k[:, :8].copy().view("<u8").ravel(); u, i = np.unique(q, return_index=True); return u, k[i]

def garde(X):
    """achats que le bot accepterait : coin ne sur pump.fun ou LaunchLab (ailleurs, des equipes achetent leurs propres coins et piegent les etrangers), pas monte trop vite (grand marche avant un quart d'heure), au moins 5 $"""
    return (X["pad"] == 1) & np.isin(X["kind"], (1, 2, 3, 4, 5)) & ~((X["kind"] == 2) & (X["age"] >= 0) & (X["age"] < 900)) & (X["mise"] >= .08)

def charge(F, sorties=False, traits=False, filtre=garde, pas=1_000_000):
    """positions gardees de plusieurs fichiers, lues par paquets pour menager la memoire -> X [, S] [, Z]"""
    A, B, C = [], [], []
    for f in F:
        X = np.memmap(f"{f}_pos.bin", P, "r"); S = np.memmap(f"{f}_sorties.bin", "f4", "r").reshape(-1, 12) if sorties else None; Z = np.memmap(f"{f}_traits.bin", "f4", "r").reshape(-1, 16) if traits else None
        for a in range(0, len(X), pas):
            x = np.array(X[a:a + pas])
            if os.path.exists(f + "_v6") and not os.environ.get("SANS_BOT"): x["g4"] = x["g4b"]      # blocs juges par la version 6 : le gain exact du bot
            k = filtre(x); A.append(x[k])
            if sorties: B.append(np.array(S[a:a + pas])[k])
            if traits: C.append(np.array(Z[a:a + pas])[k])
    r = [np.concatenate(A)]; A.clear()
    if sorties: r.append(np.concatenate(B)); B.clear()
    if traits: r.append(np.concatenate(C)); C.clear()
    return r[0] if len(r) == 1 else r
