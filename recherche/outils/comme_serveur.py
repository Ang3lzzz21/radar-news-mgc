# Ce que le petit serveur ferait vraiment : liste refaite chaque heure (notes gelees a 3 h), puis, a chaque achat d'une personne connue, un regard sur les comptes des autres personnes connues (trades bruts).
# python comme_serveur.py EPOQUES_TEST BLOC SORTIE.npz    env : W=7 AGE=1 (heures) S1=1.5
import os; os.environ.setdefault("GEL", "3 h")
import sys; sys.path.insert(0, "outils"); sys.argv, ARGS = [sys.argv[0], "", ""], sys.argv[1:]
import bloc; from analyse import garde as g0
import numpy as np
bloc.Bloc.__init__.__defaults__ = (False, (lambda X: g0(X) & np.isin(X["kind"], (1, 2))))
from enligne2 import *; from seuil import E_; from chemin_util import trades
class Gel(Notes):
    def __init__(s_, b, z, q, j, W, nl):
        s = b.s0[z]; g = b.G[z, j].astype("f8"); con = b.connu[z, j].astype("i8"); T3 = s + 18 + 49885; g3 = b.G[z, NOMS.index("3 h")].astype("f8"); k = con > T3; v = np.where(k, g3, g); t = np.where(k, T3, con); fin = s + int(W * J); A = t < fin
        Q = np.r_[q[A], q[A]]; Te = np.r_[t[A], fin[A]]; sg = np.r_[np.ones(A.sum()), -np.ones(A.sum())]; vv = np.r_[v[A], v[A]]; o = np.lexsort((Te, Q)); Q, Te = Q[o].astype("i8"), Te[o]; s_.cle = Q << 33 | np.minimum(Te, (1 << 33) - 1); s_.c = [np.r_[0, np.cumsum(x[o])] for x in (sg, sg * vv, sg * vv * vv)]; s_.deb = np.searchsorted(Q, np.arange(nl + 1))
if __name__ == "__main__":
    t0 = time.time(); TE = E_(ARGS[0]); F = [ARGS[1]]; W = float(os.environ.get("W", 7)); AGE = int(float(os.environ.get("AGE", 1)) * 3600 / .2165); S1 = float(os.environ.get("S1", 1.5)); eps = [int(e) for e in open(F[0] + "_eps.txt").read().split()]; c_ = Causal(F, eps); b = c_.b; j = NOMS.index("ses ventes"); L = []; print(f"{time.time() - t0:.0f} s", flush=True)
    for e in TE:
        a = e * 432000; lab, quand = c_.etiquettes(a); _, li = np.unique(lab, return_inverse=True); i0, i1 = np.searchsorted(b.s0, a - (W + 1) * J), np.searchsorted(b.s0, a + 432000); z0 = np.arange(i0, i1); w = c_.w[z0]; ok = (b.s0[z0] < a) | (quand[w] < b.s0[z0]) | (quand[w] >= 1 << 40)
        z = c_.un_par(z0[ok], li); q = li[c_.w[z]]; nl = int(li.max()) + 1; n0 = np.bincount(q, minlength=nl); PN = Gel(b, z[n0[q] >= 6], q[n0[q] >= 6], j, W, nl); k = b.s0[z] >= a; z, q = z[k], q[k]; T_ = b.s0[z]; n, m, t = PN.note(q, T_ - AGE); k = (n >= 10) & (t >= S1); z, q, n, t, T_ = z[k], q[k], n[k], t[k], T_[k]; mi = b.X["mint"][z]; nb = 0
        ww = c_.w[z]; o = np.lexsort((T_, mi)); z, q, n, t, T_, mi, ww = z[o], q[o], n[o], t[o], T_[o], mi[o], ww[o]; deb = np.r_[0, np.flatnonzero(mi[1:] != mi[:-1]) + 1, len(mi)]
        for x, y in zip(deb[:-1], deb[1:]):
            R = trades(int(mi[x]), [e - 1, e]); R = R[(R["prix"] > 0)]; us = R["user"]; pos = np.searchsorted(c_.uw, us); pos = np.minimum(pos, len(c_.uw) - 1); conn = c_.uw[pos] == us; signe = np.where(R["fl"] & 1 == 1, 1., -1.) * R["base"]
            for y_ in range(x, y):
                av = conn & (R["slot"] < T_[y_]); p = pos[av]
                if not len(p): L.append((e, z[y_], q[y_], n[y_], t[y_], 0., 0., 0)); continue
                u, inv = np.unique(p, return_inverse=True); s = np.bincount(inv, signe[av]); prix = float(R["prix"][np.searchsorted(R["slot"], T_[y_]) - 1]); u = u[s * prix >= .02]; pers = np.unique(li[u]); pers = pers[pers != q[y_]]
                if not len(pers): L.append((e, z[y_], q[y_], n[y_], t[y_], 0., 0., 0)); continue
                n2, m2, t2 = PN.note(pers, np.full(len(pers), T_[y_] - AGE)); g_ = n2 >= 10; t2 = np.where(g_, t2, 0); L.append((e, z[y_], q[y_], n[y_], t[y_], float(t2.max()), float(np.sort(t2)[-2]) if len(t2) > 1 else 0., int((t2 >= S1).sum()))); nb += 1
        print(e, len(z), "achats de personnes connues ;", nb, "avec un autre porteur", f"{time.time() - t0:.0f} s", flush=True)
    A = [np.array([l[k] for l in L]) for k in range(8)]; i = A[1].astype("i8"); np.savez(ARGS[2], e=A[0], q=A[2], n=A[3], t=A[4], autre=A[5], autre2=A[6], nb=A[7], g=b.G[i, j], s=b.s0[i], c=b.X["mint"][i], X=b.X[i]); print(len(i), "achats", f"{time.time() - t0:.0f} s")
