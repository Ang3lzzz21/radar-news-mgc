# Gain moyen par copie (apres 3 points) selon le nombre de coins, de wallets, le gain de la semaine et la preuve t, periode par periode.   python tranches.py "E1_E2 ..." [seuil_equipe seuil_seul]
import sys, glob, numpy as np; R = sys.argv[1].split(); T2, T1 = (float(sys.argv[2]), float(sys.argv[3])) if len(sys.argv) > 3 else (2.5, 3)
D = {r: np.load(glob.glob(f"neuf_{r}_400_5_actifs+vf20pWS4_16628.npy")[0]) for r in R}; D = {r: x[x[:, 1] >= np.where(x[:, 3] > 1, T2, T1)] for r, x in D.items()}
def ligne(nom, f):
    L = [x[f(x)][:, 0] - .03 for x in D.values()]; A = np.concatenate(L); m = [a.mean() for a in L if len(a) >= 5]
    print(f"{nom:20}" + "".join(f"|{len(a):4} {a.mean():+5.0%}" if len(a) else "|   -      " for a in L) + f"|| {len(A):4} {A.mean() if len(A) else 0:+6.1%} ±{1.645 * A.std() / max(1, len(A)) ** .5:5.1%} {A.sum():+6.1f} | {sum(x > 0 for x in m)}/{len(m)}")
print(" " * 20 + "".join(f"|{r:10}" for r in R))
ligne("toutes", lambda x: x[:, 0] > -9)
for a, b in ((10, 15), (15, 25), (25, 50), (50, 100), (100, 200), (200, 9999)): ligne(f"{a}-{b} coins", lambda x: (x[:, 2] >= a) & (x[:, 2] < b))
for a, b in ((1, 2), (2, 4), (4, 10), (10, 40), (40, 999)): ligne(f"{a}-{b} wallets", lambda x: (x[:, 3] >= a) & (x[:, 3] < b))
for a, b in ((0, .08), (.08, .12), (.12, .2), (.2, .4), (.4, 9)): ligne(f"semaine {a:.0%}-{b:.0%}", lambda x: (x[:, 10] >= a) & (x[:, 10] < b))
for a, b in ((2.5, 3), (3, 3.5), (3.5, 4.5), (4.5, 99)): ligne(f"t {a}-{b}", lambda x: (x[:, 1] >= a) & (x[:, 1] < b))
print("--- regles combinees ---")
for nom, g, n0, n1, a, b in (("actuelle 2,5/3", 0, 10, 999, 2.5, 3), ("publiee 3/3,5", 0, 10, 999, 3, 3.5), ("semaine >= 8%", .08, 10, 999, 2.5, 3), ("coins >= 25", 0, 25, 999, 2.5, 3), ("les deux", .08, 25, 999, 2.5, 3), ("les deux, 3/3,5", .08, 25, 999, 3, 3.5), ("les deux, >= 50", .08, 50, 999, 2.5, 3), ("semaine >= 10%, 25", .10, 25, 999, 2.5, 3), ("retirees (les deux)", -1, 0, 0, 2.5, 3)):
    ok = lambda x, g=g, n0=n0, n1=n1, a=a, b=b: (x[:, 10] >= g) & (x[:, 2] >= n0) & (x[:, 2] < n1) & (x[:, 1] >= np.where(x[:, 3] > 1, a, b))
    ligne(nom, ok if g >= 0 else (lambda x: (x[:, 10] < .08) | (x[:, 2] < 25)))
