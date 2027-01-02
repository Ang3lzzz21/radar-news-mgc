# Bloc de journees pret a l'emploi : une copie par personne et par coin, gains des neuf facons de revendre (vrais frais, plafond +200 %), instant ou le resultat est connu.
import sys, os, time; sys.path.insert(0, "outils"); from analyse import *; from fige_liste import REGLES, gains, personnes
NOMS = list(REGLES); H, J = 16628, 399076
class Bloc:
    def __init__(b, F, seul=False, filtre=garde):
        X, S = charge(F, sorties=True, filtre=filtre); R = gains(X, S); del S
        if seul: qui = np.unique(X["user"], return_inverse=True)[1]
        else: n_, lab = personnes(np.unique(X["user"]), F); qui = lab[np.searchsorted(n_, X["user"])]
        o = np.lexsort((X["s0"], X["mint"], qui)); p = np.ones(len(o), bool); p[1:] = (qui[o][1:] != qui[o][:-1]) | (X["mint"][o][1:] != X["mint"][o][:-1]); o = o[p]; o = o[np.argsort(X["s0"][o], kind="stable")]; b.X, qui = X[o], qui[o]; b.G = np.stack([R[n][o] for n in NOMS], 1).astype("f4"); _, b.qui = np.unique(qui, return_inverse=True); b.nu = int(b.qui.max()) + 1; b.s0 = b.X["s0"].astype("i8"); _, b.m = np.unique(b.X["mint"], return_inverse=True); b.nm = int(b.m.max()) + 1
        d = {"1 min": 277, "5 min": 1386, "30 min": 8314, "3 h": 49885, "+50/-30": H, "+100/-40": J, "+200/-50": J, "suivi": J}; b.connu = np.stack([np.where(b.X["ouvert"] <= .05, b.X["s1"].astype("i8") + 18, 1 << 40) if n == "ses ventes" else b.s0 + d[n] for n in NOMS], 1)
        b.vu = np.full(b.nm, 1 << 40); np.minimum.at(b.vu, b.m, b.s0)                      # premiere fois que quelqu'un l'achete dans le bloc
    def passe(b, j, a, W, MIN=6, PJ=40):
        """personnes d'apres les copies faites depuis a - W jours et dont le resultat est connu avant a -> N, moyenne, t, chance, ok"""
        i0, i1 = np.searchsorted(b.s0, a - W * J), np.searchsorted(b.s0, a); z = np.arange(i0, i1)[b.connu[i0:i1, j] < a]; q_, g = b.qui[z], b.G[z, j].astype("f8"); N = np.bincount(q_, minlength=b.nu); s, q = np.bincount(q_, weights=g, minlength=b.nu), np.bincount(q_, weights=g * g, minlength=b.nu); m = s / np.maximum(N, 1); t = m * np.sqrt(N) / np.sqrt(np.maximum(q / np.maximum(N, 1) - m * m, 0) + .05); jours = max(1, (a - max(a - W * J, b.s0[0])) / J); ok = (N >= MIN) & (N / jours <= PJ) & (m > 0); h = np.zeros(b.nu)
        if ok.any(): h[ok] = chances(N[ok], s[ok], q[ok]) / np.maximum(1, N[ok] / jours) ** 1.5
        return N, m, t, h, ok
    def jour(b, a, c_, W):
        """copies possibles entre a et c_, sur des coins que personne du bloc n'avait achetes avant a (dans la fenetre)"""
        i0, i1 = np.searchsorted(b.s0, a), np.searchsorted(b.s0, c_); return np.arange(i0, i1)[b.vu[b.m[i0:i1]] >= a]
def marge(g, m):
    if len(g) == 0: return 0., 0., 0
    u, i = np.unique(m, return_inverse=True); a = g.mean(); t = np.bincount(i, weights=g - a); return a, 1.64 * np.sqrt((t * t).sum()) / len(g), len(g)
