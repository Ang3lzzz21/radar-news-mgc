# Copier seulement quand la preuve est forte : chaque jour, toutes les personnes dont les copies des W derniers jours depassent un seuil (t, nombre de coins), et rien si personne ne le depasse.
# python seuil.py EPOQUES_TEST BLOC   env : FEN=2,3,5,7  LAG=0 (heures)
import sys; sys.path.insert(0, "outils"); from bloc import *
def E_(s):
    o = []
    for b in s.split(","): a, *z = b.split("-"); o += range(int(a), int(z[0] if z else a) + 1)
    return o
if __name__ == "__main__":
    t0 = time.time(); TE = E_(sys.argv[1]); F = sys.argv[2:]; FEN = [float(x) for x in os.environ.get("FEN", "2,3,5,7").split(",")]; lag = int(float(os.environ.get("LAG", 0)) * 3600 / .2165); b = Bloc(F, seul=bool(os.environ.get("SEUL"))); print(len(b.X), "copies", f"{time.time() - t0:.0f} s", flush=True); res = {}
    for j, n in enumerate(NOMS):
        for W in FEN:
            for e in TE:
                a = e * 432000; N, m, t, h, ok = b.passe(j, a, W, 4); c_ = b.jour(a + lag, a + lag + 432000, W); q = b.qui[c_]
                for MIN in (5, 10, 20):
                    for S in (2, 2.5, 3, 3.5, 4, 5, 6):
                        k = (ok & (N >= MIN) & (t >= S))[q]; i = c_[k]; _, d = np.unique(b.m[i], return_index=True); i = i[np.sort(d)]; res.setdefault((n, W, MIN, S), []).append((e, b.G[i, j], b.m[i], int((ok & (N >= MIN) & (t >= S)).sum())))
    print(f"{time.time() - t0:.0f} s"); np.save(os.environ.get("SORTIE", "essai/seuil.npy"), np.array([(k, [(e, float(g.mean()) if len(g) else np.nan, len(g), p) for e, g, m, p in v], marge(np.concatenate([x[1] for x in v]), np.concatenate([x[2] for x in v]))) for k, v in res.items()], dtype=object), allow_pickle=True)
    L = []
    for k, v in res.items():
        g = np.concatenate([x[1] for x in v]); mm = np.concatenate([x[2] for x in v]); a, e, nb = marge(g, mm)
        if nb >= 10: L.append((a - e * .6, k, a, e, nb, v))
    L.sort(key=lambda x: -x[0])
    for s, k, a, e, nb, v in L[:int(os.environ.get("NB", 25))]: print(f"{k[0]:11} {k[1]:.0f} j, {k[2]:2}+ coins, t>={k[3]} : {a:+.1%} ± {e:.1%} ({nb} coins) | " + " ".join(f"{x[0] % 100:02}:{x[1].mean():+.0%}({len(x[1])},{x[3]}p)" if len(x[1]) else f"{x[0] % 100:02}:-" for x in v))
