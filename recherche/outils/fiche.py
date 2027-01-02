# Tous les achats d'un trader (ou d'une personne) dans l'archive jugee.  python fiche.py ADRESSE[,ADRESSE...] EPOQUES -- FICHIER...
import sys; sys.path.insert(0, "outils"); from analyse import *; import time
AL = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
def b58(b):
    b = bytes(b); n = int.from_bytes(b, "big"); s = ""
    while n: n, r = divmod(n, 58); s = AL[r] + s
    return "1" * (len(b) - len(b.lstrip(b"\0"))) + s
def cle(s):
    n = 0
    for c_ in s: n = n * 58 + AL.index(c_)
    return int.from_bytes(n.to_bytes(32, "big")[:8], "little")
S_ = "autre courbe pumpswap rayV4 rayCPMM launchlab dbc dammV2 dlmm dammV1 orca rayCLMM".split()
if __name__ == "__main__":
    k = sys.argv.index("--"); W, eps, F = sys.argv[1].split(","), sys.argv[2:k], sys.argv[k + 1:]; ku, ka = adresses(eps, F[0].rsplit("/", 1)[0])
    for w in W:
        q = np.uint64(cle(w)); tot = []
        for f in F: X = np.memmap(f"{f}_pos.bin", P, "r"); i = np.flatnonzero(X["user"] == q); tot.append(np.array(X[i]))
        x = np.concatenate(tot); x = x[np.argsort(x["s0"])]; g = np.minimum(x["g4"].astype("f8"), 2); ok = garde(x); n = ok.sum()
        print(f"== {w} : {len(x)} achats copiables par le juge, {n} gardes ; copie {g[ok].mean() if n else 0:+.1%} ; a 10 s {np.minimum(x['g10'][ok], 2).mean() if n else 0:+.1%} ; chance {float(chances([max(n, 1)], [g[ok].sum()], [(g[ok] ** 2).sum()])[0]):.1%}")
        for y, z in zip(x[-60:], ok[-60:]):
            j = np.searchsorted(ku, y["mint"]); m = b58(ka[j]) if j < len(ku) and ku[j] == y["mint"] else hex(y["mint"]); print(f"  {time.strftime('%d/%m %H:%M:%S', time.gmtime(heure(y['s0'])))} {m[:10]}…{m[-4:]} {S_[y['kind']]:9} mise {y['mise']:6.2f} ({y['na']}a {y['nv']}v) rendu {y['rendu'] / max(y['mise'], 1e-9) - 1:+5.0%} | copie {y['g4']:+5.0%} a 10 s {y['g10']:+5.0%} | tenu {(y['s1'] - y['s0']) * .2165 / 60 if y['nv'] else 0:7.1f} min, reste {y['ouvert']:.0%} | cap {y['prix'] * 6e10:8,.0f} $ age {y['age'] / 60:7.1f} min saut {y['saut']:.2f}{'' if z else '  (refuse)'}")
