# La regle ferme, vecue comme en direct : les wallets d'une personne sont relies seulement par les virements deja faits a ce moment-la (nouveaux wallets compris, s'ils ont recu leur argent d'un wallet deja connu avant d'acheter).
# python causal.py EPOQUES_TEST BLOC   env : FEN=5,7 LAG=8 REGLES="ses ventes"  TMAX=60 QUI=1 (affiche les personnes choisies pour W=5, 20 coins, t>=4)
import sys; sys.path.insert(0, "outils"); from bloc import *; from seuil import E_; from scipy.sparse import coo_matrix; from scipy.sparse.csgraph import connected_components
V = np.dtype([("de", "<u8"), ("vers", "<u8"), ("slot", "<u4"), ("sol", "<f4")]); MAXD = 25
class Causal:
    def __init__(c_, F, eps):
        c_.b = b = Bloc(F, seul=True); c_.uw, c_.w = np.unique(b.X["user"], return_inverse=True); c_.nw = len(c_.uw)
        v = np.concatenate([np.fromfile(f"dec/e{e}_v.bin", V) for e in eps]); v = v[v["de"] != v["vers"]]; v = v[np.argsort(v["slot"], kind="stable")]; c_.no, inv = np.unique(np.concatenate([v["de"], v["vers"]]), return_inverse=True); n = len(v); c_.ia, c_.ib, c_.sl = inv[:n].astype("i8"), inv[n:].astype("i8"), v["slot"].astype("i8"); c_.N = len(c_.no); del v
        h = c_.ia << 32 | c_.ib; _, i = np.unique(h, return_index=True); i.sort(); c_.pa, c_.pb, c_.ps = c_.ia[i], c_.ib[i], c_.sl[i]                      # premiere fois de chaque couple
        r = c_.pb << 32 | c_.pa; hh = c_.pa << 32 | c_.pb; o = np.argsort(hh); j = np.minimum(np.searchsorted(hh[o], r), len(o) - 1); k = o[j]; ok = hh[k] == r; c_.ret = np.where(ok, np.maximum(c_.ps, c_.ps[k]), 1 << 40)     # instant ou l'aller-retour existe
        _, k = np.unique(c_.ib, return_index=True); c_.parent = np.full(c_.N, -1); c_.quand = np.full(c_.N, 1 << 40); c_.parent[c_.ib[k]] = c_.ia[k]; c_.quand[c_.ib[k]] = c_.sl[k]          # premier virement recu
        p = np.searchsorted(c_.no, c_.uw); p = np.minimum(p, c_.N - 1); c_.nd = np.where(c_.no[p] == c_.uw, p, -1); print(len(b.X), "achats de", c_.nw, "wallets ;", c_.N, "comptes,", len(c_.pa), "couples", flush=True)
    def etiquettes(c_, a, TMAX=60):
        """personne de chaque wallet, vue a l'instant a ; -> etiquette par wallet (indice de uw), et fonction pour les wallets apparus apres"""
        z = c_.ps < a; deg = np.bincount(c_.pa[z], minlength=c_.N) + np.bincount(c_.pb[z], minlength=c_.N); gros = deg > MAXD; en = np.flatnonzero((c_.quand < a) & ~gros); pi = c_.parent[en]; ok = ~gros[pi]; s1, d1 = pi[ok], en[ok]; y = (c_.ret < a) & ~gros[c_.pa] & ~gros[c_.pb]; s2, d2 = c_.pa[y], c_.pb[y]
        nb, lab = connected_components(coo_matrix((np.ones(len(s1) + len(s2), "i1"), (np.r_[s1, s2], np.r_[d1, d2])), shape=(c_.N,) * 2), directed=False); con = c_.nd >= 0; vu = np.zeros(c_.nw, bool); vu[c_.w[: np.searchsorted(c_.b.s0, a)]] = True; t = np.bincount(lab[c_.nd[con & vu]], minlength=nb); trop = t > TMAX; lab = np.where(trop[lab], -1, lab)
        # wallets apparus apres a : on remonte leur premier virement recu
        l2 = lab.copy(); neuf = np.flatnonzero(c_.quand >= a); q = neuf[~gros[c_.parent[neuf]]]; cib = c_.parent[q].copy(); fait = np.full(c_.N, -2)
        for _ in range(12):
            m = c_.quand[cib] >= a; m &= c_.parent[cib] >= 0; m &= ~gros[np.maximum(c_.parent[cib], 0)]
            if not m.any(): break
            cib[m] = c_.parent[cib[m]]
        l2[q] = np.where(c_.quand[cib] < a, lab[cib], -1) if len(q) else l2[q]
        r = np.where(c_.nd >= 0, l2[np.maximum(c_.nd, 0)], -1); seul = r < 0; r = np.where(seul, nb + np.arange(c_.nw), r); q_ = np.where(c_.nd >= 0, c_.quand[np.maximum(c_.nd, 0)], 0); return r, q_
    def un_par(c_, z, lab):
        """premier achat de chaque (personne, coin) parmi les achats z (deja en ordre de temps)"""
        l = lab[c_.w[z]]; o = np.lexsort((z, c_.b.m[z], l)); lo, mo = l[o], c_.b.m[z][o]; p = np.ones(len(o), bool); p[1:] = (lo[1:] != lo[:-1]) | (mo[1:] != mo[:-1]); return np.sort(z[o[p]])
    def jour(c_, a, j, W, lag, TMAX=60):
        b = c_.b; lab, quand = c_.etiquettes(a, TMAX); u, li = np.unique(lab, return_inverse=True); nl = len(u); i0, i1 = np.searchsorted(b.s0, a - W * J), np.searchsorted(b.s0, a); z = c_.un_par(np.arange(i0, i1), li); z = z[b.connu[z, j] < a]; q = li[c_.w[z]]; g = b.G[z, j].astype("f8"); N = np.bincount(q, minlength=nl); s, qq = np.bincount(q, weights=g, minlength=nl), np.bincount(q, weights=g * g, minlength=nl); m = s / np.maximum(N, 1); t = m * np.sqrt(N) / np.sqrt(np.maximum(qq / np.maximum(N, 1) - m * m, 0) + .05); jours = max(1, (a - max(a - W * J, b.s0[0])) / J); ok = (N >= 4) & (N / jours <= 40) & (m > 0); t = np.where(ok, t, 0)
        k0, k1 = np.searchsorted(b.s0, a + lag), np.searchsorted(b.s0, a + lag + 432000); k = np.arange(k0, k1); k = k[b.vu[b.m[k]] >= a]; w = c_.w[k]; bon = (quand[w] < b.s0[k]) | (quand[w] >= 1 << 40) | (quand[w] < a); k = k[bon]; k = c_.un_par(k, li); return li, N, m, t, k, li[c_.w[k]]
if __name__ == "__main__":
    t0 = time.time(); TE = E_(sys.argv[1]); F = sys.argv[2:]; FEN = [float(x) for x in os.environ.get("FEN", "5,7").split(",")]; lag = int(float(os.environ.get("LAG", 8)) * 3600 / .2165); R = os.environ.get("REGLES", "ses ventes").split(","); eps = sorted({int(e) for f in F for e in open(f + "_eps.txt").read().split()}); c_ = Causal(F, eps); b = c_.b; print(f"{time.time() - t0:.0f} s", flush=True); res = {}; from chemin_util import b58; U, K = adresses(eps)
    for e in TE:
        a = e * 432000
        for r in R:
            j = NOMS.index(r)
            for W in FEN:
                li, N, m, t, k, q = c_.jour(a, j, W, lag, int(os.environ.get("TMAX", 60)))
                for MIN in (5, 10, 20):
                    for S in (3, 3.5, 4, 5): p = (N >= MIN) & (t >= S); i = k[p[q]]; _, d = np.unique(b.m[i], return_index=True); i = i[np.sort(d)]; res.setdefault((r, W, MIN, S), []).append((e, b.G[i, j], b.m[i], int(p.sum())))
                if os.environ.get("QUI") and W == FEN[0] and r == R[0]:
                    for p in np.flatnonzero((N >= int(os.environ.get("QMIN", 20))) & (t >= float(os.environ.get("QT", 4)))):
                        ii = k[q == p]; g = b.G[ii, j]; ws = np.flatnonzero(li == p); hist = np.isin(c_.w, ws); x = b.X[hist & (b.s0 < a)]; print(f"  {e} t={t[p]:4.1f} {m[p]:+.0%} sur {N[p]} | ensuite {g.mean() if len(g) else 0:+.0%} ({len(g)}) | mise {np.median(x['mise']):.2f}, niveau {np.median(x['prix']) / 2.795899e-8:.1f}, age {np.median(np.abs(x['age'])):.0f} s | {len(ws)} wallets " + " ".join(b58(K[np.searchsorted(U, c_.uw[y])])[:12] for y in ws[:4]))
        print(e, f"{time.time() - t0:.0f} s", flush=True)
    for (r, W, MIN, S), v in res.items(): g, mm = np.concatenate([x[1] for x in v]), np.concatenate([x[2] for x in v]); a, e_, nb = marge(g, mm); print(f"{r} {W:.0f} j {MIN:2}+ t>={S:3} : {a:+.1%} ± {e_:.1%} ({nb}) | " + " ".join(f"{x[0] % 100:02}:{x[1].mean():+.0%}({len(x[1])},{x[3]}p)" if len(x[1]) else f"{x[0] % 100:02}:-({x[3]}p)" for x in v))
