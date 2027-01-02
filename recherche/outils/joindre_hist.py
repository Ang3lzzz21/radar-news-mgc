# Ajoute l'histoire d'un bloc (histoire_wallet.py) a l'histoire de tous les jours : essai/hist_tout.npz. Un jour deja connu n'est pas change.   python joindre_hist.py essai/hist_BLOC.npz
import sys, os, numpy as np; N, T = np.load(sys.argv[1]), "essai/hist_tout.npz"; A = {x: N[x] for x in N.files}
if os.path.exists(T):
    V = np.load(T); k = ~np.isin(A["e"], np.unique(V["e"])); A = {x: np.concatenate([V[x], A[x][k]]) for x in A}
np.savez("essai/hist_tout.tmp.npz", **A); os.replace("essai/hist_tout.tmp.npz", T); print("histoire :", len(A["u"]), "lignes, jours", A["e"].min(), "a", A["e"].max(), "manquent", sorted(set(range(A["e"].min(), A["e"].max() + 1)) - set(np.unique(A["e"]).tolist())))
