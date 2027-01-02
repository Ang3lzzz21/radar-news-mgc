# Outils communs : retrouver des cles par debut d'adresse, lire tous les trades d'un coin
import sys, os, time; sys.path.insert(0, "outils"); from analyse import *; from fiche import b58
AL = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
class Cles:
    def __init__(s, eps): s.ku, s.ka = adresses(eps); s.v = s.ka[:, :8].copy().view(">u8").ravel().astype("u8")
    def cherche(s, pref):
        out = []
        for L_ in (44, 43):
            a = b = 0
            for c_ in pref + "1" * (L_ - len(pref)): a = a * 58 + AL.index(c_)
            for c_ in pref + "z" * (L_ - len(pref)): b = b * 58 + AL.index(c_)
            b = min(b, (1 << 256) - 1)
            if a >= 1 << 256: continue
            x, y = int.from_bytes(a.to_bytes(32, "big")[:8], "big"), int.from_bytes(b.to_bytes(32, "big")[:8], "big"); z = np.flatnonzero((s.v >= np.uint64(x)) & (s.v <= np.uint64(y))); out += [int(s.ku[i]) for i in z if b58(s.ka[i]).startswith(pref)]
        return sorted(set(out))
    def nom(s, k): j = np.searchsorted(s.ku, np.uint64(k)); return b58(s.ka[j]) if j < len(s.ku) and s.ku[j] == np.uint64(k) else hex(int(k))
def trades(m, eps):
    l = []
    for e in eps:
        i = np.fromfile(f"dec/e{e}_r.idx", "<u8"); R = np.memmap(f"dec/e{e}_r.bin", T, "r"); p = m & 63; x = R[int(i[p]):int(i[p + 1])]; cl = x["mint"]; a, c_ = np.searchsorted(cl, np.uint64(m)), np.searchsorted(cl, np.uint64(m), side="right")
        if c_ > a: l.append(np.array(x[a:c_]))
    if not l: return np.zeros(0, T)
    x = np.concatenate(l); return x[np.lexsort((x["tx"], x["slot"]))]
def propre(x, mini=0):
    """trades dont le prix compte vraiment : marche connu, prix en SOL, assez d'argent (au moins 40 % du plus gros marche des 8 trades d'avant et des 64 d'apres), sans prix isole aberrant"""
    x = x[(x["prix"] > 0) & (x["liq"] > max(mini, 0)) & (x["fl"] & 8 == 0)]; n = len(x)
    if n < 2: return x
    l = x["liq"].astype("f8"); av, ap = l.copy(), l.copy()
    for d in range(1, 8): av[d:] = np.maximum(av[d:], l[:-d]) if n > d else av[d:]
    k = 1; ap = l.copy()                                   # maximum glissant vers l'avant sur 64 trades (par doublement)
    while k < 64: b = ap.copy(); b[:-k] = np.maximum(ap[:-k], ap[k:]) if n > k else b[:-k]; ap = b; k *= 2
    x = x[l >= .4 * np.minimum(av, ap)]; n = len(x)
    if n < 7: return x
    p = np.log(x["prix"].astype("f8")); q = np.pad(p, 5, mode="edge"); m = np.median(np.lib.stride_tricks.sliding_window_view(q, 11), axis=1); return x[np.abs(p - m) < 1.4]
