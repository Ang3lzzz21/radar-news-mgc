# Outil commun de la regle en ligne : note (nombre, moyenne, t) d'un groupe de wallets a n'importe quel instant.
import sys; sys.path.insert(0, "outils"); from causal import *
class Notes:
    """evenements (resultats connus, coins ouverts vus a 3 h, sorties de fenetre) d'une suite de copies z attribuees aux groupes q -> note(q, instant)"""
    def __init__(s_, b, z, q, j, W, nl):
        r = NOMS[j]; s = b.s0[z]; g = b.G[z, j].astype("f8"); con = b.connu[z, j].astype("i8"); fin = s + int(W * J); T3 = s + 18 + 49885; g3 = b.G[z, NOMS.index("3 h")].astype("f8"); evs = []
        def ev(m, t, dn, v, sg): evs.append((q[m], t[m], np.full(int(m.sum()), dn, "i4"), sg * v[m], sg * v[m] ** 2))
        ouv = (con > T3) & (r == "ses ventes"); A = ~ouv & (con < fin); ev(A, con, 1, g, 1); ev(A, fin, -1, g, -1); ev(ouv, T3, 1, g3, 1); B = ouv & (con < fin); ev(B, con, 0, g3, -1); ev(B, con, 0, g, 1); ev(B, fin, -1, g, -1); D = ouv & ~B; ev(D, fin, -1, g3, -1)
        Q, Te, N, S, Q2 = [np.concatenate([x[i] for x in evs]) for i in range(5)]; o = np.lexsort((Te, Q)); Q, Te = Q[o].astype("i8"), Te[o]; s_.cle = Q << 33 | np.minimum(Te, (1 << 33) - 1); s_.c = [np.r_[0, np.cumsum(x[o])] for x in (N, S, Q2)]; s_.deb = np.searchsorted(Q, np.arange(nl + 1))
    def note(s_, q, T):
        q = np.asarray(q, "i8"); h = np.searchsorted(s_.cle, q << 33 | np.asarray(T, "i8")); d = s_.deb[q]; n = s_.c[0][h] - s_.c[0][d]; m = (s_.c[1][h] - s_.c[1][d]) / np.maximum(n, 1); v = np.maximum((s_.c[2][h] - s_.c[2][d]) / np.maximum(n, 1) - m * m, 0); return n, m, m * np.sqrt(np.maximum(n, 0)) / np.sqrt(v + .05)
class Jour:
    """une journee de test : personnes connues au debut du jour, copies possibles, notes par personne et par wallet"""
    def __init__(s, c_, e, W=7, r="ses ventes", solo=True):
        b = c_.b; s.a = a = e * 432000; s.j = j = NOMS.index(r); lab, quand = c_.etiquettes(a); _, s.li = np.unique(lab, return_inverse=True); i0, i1 = np.searchsorted(b.s0, a - W * J), np.searchsorted(b.s0, a + 432000); z0 = np.arange(i0, i1); w = c_.w[z0]; ok = (b.s0[z0] < a) | (quand[w] < b.s0[z0]) | (quand[w] >= 1 << 40)
        z = c_.un_par(z0[ok], s.li); q = s.li[c_.w[z]]; s.nl = int(s.li.max()) + 1; n0 = np.bincount(q, minlength=s.nl); s.P = Notes(b, z[n0[q] >= 6], q[n0[q] >= 6], j, W, s.nl); k = b.s0[z] >= a; s.z, s.q = z[k], q[k]
        if solo: z = c_.un_par(z0, np.arange(c_.nw)); q = c_.w[z]; n0 = np.bincount(q, minlength=c_.nw); k = n0[q] >= 5; s.S = Notes(b, z[k], q[k], j, W, c_.nw)
        s.o = np.argsort(s.li, kind="stable"); s.d = np.searchsorted(s.li[s.o], np.arange(s.nl + 1))
    def wallets(s, q): return s.o[s.d[q]:s.d[q + 1]]
