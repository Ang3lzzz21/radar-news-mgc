# Que devient le portefeuille si on exige une preuve plus forte ?   python seuils.py "E1_E2 …" [FRAIS par ordre]
import sys, numpy as np; R_, FR = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else ".001"; sys.argv = ["x", "1.67", R_]; src = open("portefeuille3.py").read().split("if __name__")[0]
src = src.replace("m + .02 > libre or", "m + .02 > libre or not permis[i] or").replace("[:, :10]", "").replace(".001", FR); exec(src)
B = [tuple(map(int, r.split("_"))) for r in R_.split()]; ep = A[:, 6]; t, w = A[:, 1], A[:, 3]; J = 86400 / .2165; fr = .01 + 2 * float(FR) / .05 / 2
def ligne(nom, p):
    global permis; permis = p; L = []
    for a, b in B:
        z = np.flatnonzero((ep >= a) & (ep <= b)); x = joue(.03, 10, arret=True, debut=deb[z[0]], duree=deb[z[-1]] - deb[z[0]]); gg = (g[z] - fr)[p[z]]; L.append(f"{100 * x[0]:4.0f}$ {x[1]:+4.0%} {len(gg):3d}x{gg.mean() if len(gg) else 0:+5.1%}")
    S = np.concatenate([np.arange(deb[(ep >= a) & (ep <= b)].min(), max(deb[(ep >= a) & (ep <= b)].max() - 5 * J, deb[(ep >= a) & (ep <= b)].min() + 1), J / 4) for a, b in B if b - a > 3])
    d = [joue(.03, 10, arret=True, debut=a, duree=5 * J) for a in S]; f = np.array([q[0] for q in d]); r = np.array([q[1] for q in d])
    print(f"{nom:10}", " | ".join(L), f"|| 5 jours : {100 * np.percentile(f, 10):.0f}/{100 * np.median(f):.0f}/{100 * np.percentile(f, 90):.0f}$, perdant {np.mean(f < .995):.0%}, recul 1 sur 10 {np.percentile(r, 10):+.0%}")
print(f"frais {FR} par ordre ; 100 $ par periode (arret a un tiers), pire recul, copies et gain moyen apres frais\n{'':10} " + " | ".join(f"{r:^22}" for r in R_.split()))
for nom, a, b in (("2,5/3", 2.5, 3), ("2,75/3,25", 2.75, 3.25), ("3/3", 3, 3), ("3/3,5", 3, 3.5), ("3,25/3,5", 3.25, 3.5), ("3,5/3,5", 3.5, 3.5), ("4/4", 4, 4)): ligne(nom, np.where(w >= 2, t >= a, t >= b))
