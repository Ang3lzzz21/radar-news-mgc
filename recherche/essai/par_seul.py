# Copies des personnes a un seul wallet, et selon le nombre de coins, avec la preuve 3 / 3,5.   python par_seul.py "E1_E2 …"
import sys, numpy as np; R = sys.argv[1].split(); X = [np.load(f"neuf_{r}_400_5_actifs+vf20pWS4_16628.npy") for r in R]
def c(x): return f"{len(x):4d} {x.mean():+6.1%} {x.sum():+6.1f}" if len(x) else "   -             "
def l(nom, f):
    L = [(A[:, 0] - .03)[f(A)] for A in X]; k = [x for x in L if len(x) > 2]; print(f"{nom:28}", " | ".join(c(x) for x in L), "|", c(np.concatenate(L)), f"| {sum(x.sum() > 0 for x in k)}/{len(k)}")
garde = lambda A: np.where(A[:, 3] >= 2, A[:, 1] >= 3, A[:, 1] >= 3.5)
print(" " * 28, " | ".join(f"{r:^18}" for r in R)); l("retirees par 3/3,5", lambda A: ~garde(A)); l("gardees par 3/3,5", garde)
l("seuls, t 3 a 3,5", lambda A: (A[:, 3] < 2) & (A[:, 1] < 3.5)); l("seuls, t >= 3,5", lambda A: (A[:, 3] < 2) & (A[:, 1] >= 3.5)); l("plusieurs, t 2,5 a 3", lambda A: (A[:, 3] >= 2) & (A[:, 1] < 3)); l("plusieurs, t >= 3", lambda A: (A[:, 3] >= 2) & (A[:, 1] >= 3))
for a, b in ((10, 15), (15, 25), (25, 50), (50, 9999)): l(f"gardees, {a} a {b} coins", lambda A: garde(A) & (A[:, 2] >= a) & (A[:, 2] < b))
for a, b in ((2, 3), (3, 6), (6, 999)): l(f"gardees, {a} a {b} wallets", lambda A: garde(A) & (A[:, 3] >= a) & (A[:, 3] < b))
for a, b in ((0, .1), (.1, .2), (.2, .4), (.4, 99)): l(f"gardees, semaine {a} a {b}", lambda A: garde(A) & (A[:, 10] >= a) & (A[:, 10] < b))
