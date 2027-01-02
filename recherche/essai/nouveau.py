# Le resultat d'une periode, regle actuelle et regle plus exigeante (N).   python nouveau.py E1_E2
import sys, numpy as np; R = sys.argv[1]
for s in ("", "N"):
    try: A = np.load(f"neuf_{R}_400_5_actifs+vf20pWS4{s}_16628.npy")
    except OSError: print(s or "actuel", "pas encore"); continue
    g, ep = A[:, 0] - .03, A[:, 6].astype(int); print(f"{s or 'actuel':7}", len(g), f"{g.mean():+.1%} ± {1.645 * g.std() / len(g) ** .5:.1%}", f"gagnantes {np.mean(g > 0):.0%} |", " ".join(f"{e}:{g[ep == e].sum():+.1f}({(ep == e).sum()})" for e in range(ep.min(), ep.max() + 1)))
