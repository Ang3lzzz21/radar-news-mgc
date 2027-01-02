# Le vrai code du carnet (carnet.py), plusieurs jours de suite comme sur le serveur : fichier de depart, puis liste refaite chaque heure, payeurs cherches au rythme du serveur, virements vus en direct.   python rejoue_serveur.py E1-E2 BLOC DEPART.xz CONFIGS [IM3.npz]     CONFIGS = BUDGET:MINI:ORDRE,... (ORDRE : actifs, neufs = vus pour la premiere fois depuis moins de deux jours d'abord) ; un processus par config, trois a la fois, memoire partagee
import sys, os, time, collections, tempfile; sys.path.insert(0, "outils"); MES = sys.argv[1:]; sys.argv = [sys.argv[0], "", "", ""]; import bloc; from analyse import garde as g0
bloc.Bloc.__init__.__defaults__ = (False, (lambda X: g0(X) & np.isin(X["kind"], (1, 2))))
import numpy as np; from comme_serveur2 import histoire; from enligne2 import *; from causal import MAXD; from pathlib import Path
sys.dont_write_bytecode = True; sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[2])); import carnet as k
DERNIER = [None]
def personnes_(frais=False): q = C.personnes() if frais or DERNIER[0] is None else DERNIER[0]; return {x: q.comptes[q.racine(i)] for i, x in enumerate(q.comptes)}
t0 = time.time(); E, EF = map(int, MES[0].split('-')); F = [MES[1]]; eps = [int(e) for e in open(F[0] + "_eps.txt").read().split()]; c_ = Causal(F, eps); b = c_.b; j = NOMS.index("ses ventes"); a = E * 432000; H = int(int(os.environ.get('HEURE', 3600)) / .2165); MES[3] += ',' + MES[3] + 'N' if MES[3].endswith('pWS4') and ',' not in MES[3] else ''; CONFIGS = [x.split(':') for x in MES[3].split(',')]
T3 = b.s0 + 18 + 49885; con = b.connu[:, j].astype("i8"); gel = con > T3; g = np.where(gel, b.G[:, NOMS.index("3 h")], b.G[:, j]).astype("f8"); fin = np.where(gel, T3, con); res = b.G[:, j].astype("f8")
cle, eo, cn = histoire(); ba = (c_.uw.astype("u8") >> np.uint64(12)) << np.uint64(12); i0_ = np.searchsorted(cle, ba); FINAL = (EF + 1) * 432000
def du_jour(e):
    global vx, gros
    vx = cn[np.searchsorted(cle, ba | np.uint64(e - 7))] - cn[i0_]; z = c_.ps < e * 432000; gros = np.bincount(c_.pa[z], minlength=c_.N) + np.bincount(c_.pb[z], minlength=c_.N) > MAXD
du_jour(E); par_parent = np.argsort(c_.parent, kind='stable'); cp = c_.parent[par_parent]; n2w = np.full(c_.N, -1); ok = c_.nd >= 0; n2w[c_.nd[ok]] = np.flatnonzero(ok)
U, K = adresses(eps); iu = np.searchsorted(U, c_.uw); nom = {}; signe = lambda u: int(np.uint64(u).astype("i8"))
def adr(w):
    if w not in nom: nom[w] = k.adresse(bytes(K[iu[w]]))
    return nom[w]
vraie = k.cle; k.cle = lambda x: x if isinstance(x, int) else vraie(x)
no = c_.no.astype("i8"); ordre = np.argsort(no); place = lambda x: (lambda i: int(ordre[i]) if i < len(no) and no[ordre[i]] == x else -1)(int(np.searchsorted(no[ordre], x)))
par_cle = {}; rang_no = no[ordre]
def noeud(x):
    i = int(np.searchsorted(rang_no, x)); return int(ordre[i]) if i < len(rang_no) and rang_no[i] == x else -1
debuts, neufs_debuts = {}, []
def etudier(x, niveau, T):
    n = noeud(x)
    if n < 0: return 0, 1
    if niveau and gros[n]: return 0, -1
    w = n2w[n]
    if w >= 0 and vx[w] and not niveau: return 0, 0
    q = int(c_.quand[n]); return (int(no[c_.parent[n]]), 1) if T - 15 * J < q < T else (0, 1)
i0 = np.searchsorted(b.s0, a - 2 * J); zz = np.arange(i0, np.searchsorted(b.s0, FINAL)); of = zz[np.argsort(fin[zz], kind="stable")]; uk = c_.uw.astype("i8"); coin = b.X["mint"].astype("i8"); wde = {int(x): i for i, x in enumerate(uk)}
VU = []
if not os.environ.get('COURT'): IM = np.load(MES[4]); m0 = (IM['var'] == 0) & (IM['e'] >= E) & (IM['e'] <= EF) & (IM['vw'] == 0) & (IM['n'] >= 10) & (IM['t'] >= np.where(IM['tk'] >= 2, 2.5, 3)); i_ = np.flatnonzero(m0); i_ = i_[np.lexsort((IM['s'][i_], IM['c'][i_]))]; i_ = i_[np.r_[True, IM['c'][i_][1:] != IM['c'][i_][:-1]]]; i_ = i_[np.argsort(IM['s'][i_])]; VU = [(int(IM['s'][i]), int(IM['c'][i].astype('i8')), int(IM['w'][i]), int(IM['n'][i]), round(float(IM['t'][i]), 2), int(IM['tk'][i]), round(float(IM['g'][i]), 2)) for i in i_]
print(len(VU), 'copies de reference'); import multiprocessing as mp; places = mp.get_context("fork").Semaphore(3); enfants = []; sys.stdout.flush()
if any('o' in x[2].partition('+')[2] for x in CONFIGS): SCLE = c_.ia.astype('i8') * (1 << 32) + c_.sl.astype('i8'); o_ = np.argsort(SCLE, kind='stable'); SCLE, SVERS, SDE = SCLE[o_], c_.ib[o_].astype('i4'), c_.ia[o_].astype('i4'); del o_
def personnes_carnet(self):
    self.b.executescript("CREATE TEMP TABLE IF NOT EXISTS utiles (cle INT, payeur INT); DELETE FROM utiles;")
    self.b.execute("INSERT INTO utiles SELECT cle, payeur FROM liens WHERE payeur != 0 AND payeur NOT IN (SELECT cle FROM plateformes) AND cle NOT IN (SELECT cle FROM plateformes)"
        " AND payeur NOT IN (SELECT payeur FROM liens GROUP BY payeur HAVING COUNT(*) > 25) AND cle NOT IN (SELECT cle FROM liens WHERE payeur != 0 GROUP BY cle HAVING COUNT(*) > 25)")
    p = k.Personnes(x for x, in self.b.execute("SELECT cle FROM utiles UNION SELECT payeur FROM utiles ORDER BY 1"))
    for x, y in self.b.execute("SELECT cle, payeur FROM utiles"): p.unir(x, y)
    DERNIER[0] = p; return p
k.Carnet.personnes = personnes_carnet
if any('v' in x[2].partition('+')[2] for x in CONFIGS): CLEV = c_.ib.astype('i8') * (1 << 32) + c_.sl.astype('i8'); o_ = np.argsort(CLEV, kind='stable'); CLEV, DEV = CLEV[o_], c_.ia[o_].astype('i4'); del o_; print(len(CLEV), 'virements', flush=True)
if any('f' in x[2].partition('+')[2] for x in CONFIGS): ACT = np.sort(np.r_[c_.w.astype('i8') * (1 << 32) + b.s0.astype('i8'), c_.w.astype('i8') * (1 << 32) + np.minimum(con, (1 << 32) - 1)])
def dernier_echange(w, T):
    i = int(np.searchsorted(ACT, int(w) * (1 << 32) + T)) - 1 - KF
    return int(ACT[i] & 0xffffffff) if i >= 0 and ACT[i] >> 32 == w else 0
for BUDGET, MINI, ORDRE in CONFIGS:
    if (p := os.fork()): enfants.append(p); continue
    break
else:
    for p in enfants: os.waitpid(p, 0)
    os._exit(0)
places.acquire(); BUDGET, MINI, t0 = int(BUDGET), int(MINI), time.time(); import re; k.WALLETS_MAX = 200 if 'W' in ORDRE.partition('+')[2] else k.WALLETS_MAX; k.NOTE_MIN, k.NOTE_SEUL = (3, 3.5) if 'N' in ORDRE.partition('+')[2] else (2.5, 3); KF = int((re.findall(r'f(\d+)', ORDRE.partition('+')[2]) or [0])[0]); CF = 5 + KF // 2
d = Path(tempfile.mkdtemp(prefix='rejoue_', dir='essai')); C = k.Carnet(d / "carnet.db"); C.commencer(Path(MES[2])); print("depart", C.bloc, "jour", a, f"{time.time() - t0:.0f} s", flush=True)

T_ = a; copies, deja, liste, vus = [], set(), [], 0
def a_chercher():
    o = f"(MIN(debut) > {T_ - 2 * J}) DESC, COUNT(*) DESC" if ORDRE.startswith("neufs") else "COUNT(*) DESC"
    return [x for x, in C.b.execute(f"SELECT (SELECT adresse FROM adresses WHERE cle = wallet) FROM copies WHERE wallet NOT IN (SELECT cle FROM liens) GROUP BY wallet HAVING COUNT(*) BETWEEN ? AND ? ORDER BY {o} LIMIT ?", (MINI, k.COPIES_MAX, max(2000, 3 * BUDGET)))]
def apprendre(lignes):
    C.b.executemany("INSERT OR IGNORE INTO plateformes VALUES (?)", [(x,) for x, _, q in lignes if q < 0]); C.b.executemany("INSERT OR IGNORE INTO liens VALUES (?,?,?)", [(x, q or 0, C.bloc) for x, q, _ in lignes]); C.b.executemany("INSERT OR IGNORE INTO adresses VALUES (?,?)", [(x, adr(wde[x])) for x, _, _ in lignes if x in wde])
jour = E; nliens = 0; vus_s = lies_s = lies_e = prometteurs = vus_o = lies_o = 0; FL = ORDRE.partition('+')[2]; PLUS = '+' in ORDRE
KS = float((re.search(r'S([0-9.]+)', FL) or [0, 1])[1]); evites = []
while T_ < FINAL:
    if T_ // 432000 != jour: jour = T_ // 432000; du_jour(jour)
    L = of[(fin[of] >= T_ - (H if T_ > a else 0)) & (fin[of] < T_)] if T_ > a else of[(fin[of] < a) & (b.s0[of] < a) & (fin[of] >= a)]
    ws = c_.w[L]; C.b.executemany("INSERT OR IGNORE INTO adresses VALUES (?,?)", [(int(uk[w]), adr(int(w))) for w in np.unique(ws)]); C.b.executemany("INSERT OR IGNORE INTO copies VALUES (?,?,?,?,?)", [(int(uk[w]), int(coin[i]), int(b.s0[i]), int(fin[i]), float(g[i])) for w, i in zip(ws, L)])
    if 's' in FL and T_ > a:                                 # le service donne d'un coup qui a paye, dans les trois derniers quarts d'heure, les wallets qui viennent d'acheter pour la premiere fois
        z = np.arange(np.searchsorted(b.s0, T_ - H), np.searchsorted(b.s0, T_)); w_, i_z = np.unique(c_.w[z], return_index=True); z = z[i_z]; m = (vx[w_] == 0) & (c_.nd[w_] >= 0); w_, z = w_[m], z[m]
        for w, s_ in zip(w_.tolist(), b.s0[z].tolist()):
            y = int(c_.nd[w]); vus_s += 1
            for niveau in range(2):
                q_ = int(c_.quand[y]); ky = int(no[y])
                if ky in debuts or not s_ - 12500 <= q_ < T_: break
                py = int(c_.parent[y]); debuts[ky] = (int(no[py]), 1); neufs_debuts.append((ky, int(no[py]), 1)); lies_s += 1; y = py
                if gros[y]: break
    if 'v' in FL and T_ > a:                                 # exactement comme le serveur : tous les wallets qui viennent d'acheter et dont on ne sait rien, premier virement recu dans la fenetre, puis pareil pour ces payeurs
        z = np.arange(np.searchsorted(b.s0, T_ - H), np.searchsorted(b.s0, T_)); w_, i_z = np.unique(c_.w[z], return_index=True); w_ = w_[np.argsort(i_z)]; w_ = w_[c_.nd[w_] >= 0]; L_ = c_.nd[w_]; vus_s += len(w_); T0_ = T_ - max(12500, H)
        for niveau in range(2):
            L_ = np.array([y for y in L_.tolist() if not C.b.execute("SELECT 1 FROM liens WHERE cle = :x UNION SELECT 1 FROM plateformes WHERE cle = :x", {"x": int(no[y])}).fetchone()], "i8")
            if not len(L_): break
            i_ = np.searchsorted(CLEV, L_ * (1 << 32) + T0_); ok_ = (i_ < len(CLEV)); i_ = np.minimum(i_, len(CLEV) - 1); ok_ &= (CLEV[i_] >> 32 == L_) & ((CLEV[i_] & 0xffffffff) < T_); de_ = DEV[i_][ok_]; vr = L_[ok_]
            apprendre([(int(no[y]), int(no[p_]), 1) for y, p_ in zip(vr.tolist(), de_.tolist())]); lies_s += len(vr); L_ = np.unique(de_)
    if 'o' in FL and T_ > a:                                 # et les virements envoyes pendant l'heure par tous les wallets qui viennent d'acheter ou de vendre : gains ranges sur un autre compte, wallet suivant rempli
        z = np.flatnonzero(((b.s0 >= T_ - H) & (b.s0 < T_)) | ((con >= T_ - H) & (con < T_))); w_ = np.unique(c_.w[z]); L_ = c_.nd[w_]; L_ = L_[L_ >= 0]; vus_o += len(w_)
        lo_ = np.searchsorted(SCLE, L_ * (1 << 32) + T_ - H); hi_ = np.searchsorted(SCLE, L_ * (1 << 32) + T_); i_ = np.concatenate([np.arange(x_, y_) for x_, y_ in zip(lo_, hi_) if y_ > x_] or [np.zeros(0, "i8")])
        pr_ = np.unique(np.c_[SVERS[i_], SDE[i_]], axis=0); lies_o += len(pr_); apprendre([(int(no[x_]), int(no[y_]), 1) for x_, y_ in pr_.tolist()])
        if 'O' in FL and len(pr_):                           # puis les virements envoyes par ces comptes-la
            L_ = np.unique(pr_[:, 0]).astype('i8'); lo_ = np.searchsorted(SCLE, L_ * (1 << 32) + T_ - H); hi_ = np.searchsorted(SCLE, L_ * (1 << 32) + T_); hi_ = np.minimum(hi_, lo_ + 26); i_ = np.concatenate([np.arange(x_, y_) for x_, y_ in zip(lo_, hi_) if y_ > x_] or [np.zeros(0, "i8")])
            pr_ = np.unique(np.c_[SVERS[i_], SDE[i_]], axis=0); lies_o += len(pr_); apprendre([(int(no[x_]), int(no[y_]), 1) for x_, y_ in pr_.tolist()])
    if 'e' in FL and T_ > a: DERNIER[0] = None
    if 'e' in FL and T_ > a:                                 # les virements envoyes pendant l'heure par les personnes prometteuses (3 coins et plus, note 1,5 et plus), a des comptes neufs
        P_ = personnes_(); inv = collections.defaultdict(list); d_ = collections.defaultdict(dict)
        for w__, c__, g__ in C.b.execute("SELECT wallet, coin, gain FROM copies ORDER BY debut"): d_[P_.get(w__, w__)].setdefault(c__, g__)
        pr = {p_ for p_, y in d_.items() if 3 <= len(y) <= k.COPIES_MAX and k.note(len(y), sum(y.values()), sum(z_ * z_ for z_ in y.values())) >= 1.5}; del d_
        for x_, p_ in P_.items():
            if p_ in pr: inv[p_].append(x_)
        senders = [y for p_ in pr for y in (inv.get(p_) or [p_]) if len(inv.get(p_, ())) <= 200]; prometteurs = max(prometteurs, len(senders))
        for ky in senders:
            n = noeud(ky); fait = 0
            if n < 0: continue
            for y in par_parent[np.searchsorted(cp, n):np.searchsorted(cp, n, side="right")]:
                if T_ - H <= c_.quand[y] < T_ and fait < 25:
                    fait += 1; k2 = int(no[y])
                    if k2 not in debuts: debuts[k2] = (ky, 1); neufs_debuts.append((k2, ky, 1)); lies_e += 1
    C.bloc = T_; apprendre(neufs_debuts); neufs_debuts = []; bons, a_ch = C.bons(); a_ch = a_chercher(); C.b.commit(); de = {}
    for x in bons:
        for w in x[3]:
            if vraie(w) in wde: de[wde[vraie(w)]] = x
    P_ = personnes_(); assert T_ > a + 2 * H or P_ == personnes_(True); inv = collections.defaultdict(list); surveilles = 0  # le groupement que bons() vient de faire ; verifie aux trois premieres heures
    for x_, p_ in P_.items(): inv[p_].append(x_)
    for x in bons:
        k0 = vraie(x[3][0]); g_ = inv.get(P_.get(k0, k0), [k0]); surveilles += len(g_)
        if False:
            for y in g_:
                if y in wde: de.setdefault(wde[y], x)
    file = [(int(c_.nd[w]), x) for w, x in de.items() if c_.nd[w] >= 0]
    if 'p' in FL:                                            # leurs comptes payeurs aussi
        for x in bons:
            k0 = vraie(x[3][0]); file += [(noeud(y), x) for y in inv.get(P_.get(k0, k0), [k0]) if y not in wde and noeud(y) >= 0]
    RAT = 2 * J if 'r' in FL else 0; des = {}; combien = collections.Counter()   # virements vus en direct pendant l'heure : comptes neufs payes par un wallet suivi
    while file:
        n, x = file.pop(); ENF = par_parent[np.searchsorted(cp, n):np.searchsorted(cp, n, side="right")]; DEP = T_ - RAT
        if 'f' in FL and len(ENF):
            DEP = max(T_ - 2 * J, dernier_echange(n2w[n], T_) if n2w[n] >= 0 else 0); q_ = np.sort(c_.quand[ENF][(c_.quand[ENF] >= DEP) & (c_.quand[ENF] < T_)]); DEP = int(q_[-CF]) if len(q_) > CF else DEP
            if 'g' in FL: DEP = min(DEP, T_ - 12500)
        for y in ENF:
            if DEP <= c_.quand[y] < (T_ if 'n' in FL and n2w[n] >= 0 and vx[n2w[n]] else T_ + H) and combien[n] < 25:
                combien[n] += 1; ky = int(no[y]); debuts.setdefault(ky, (int(no[n]), 1)); neufs_debuts.append((ky, int(no[n]), 1)); file.append((int(y), x)); w = n2w[y]
                if w >= 0 and w not in de: des[int(w)] = (int(c_.quand[y]), x); nliens += 1
    de.update({w: x for w, (_, x) in des.items()})
    # les achats de l'heure qui vient, dans l'ordre
    z = np.arange(np.searchsorted(b.s0, T_), np.searchsorted(b.s0, min(T_ + H, FINAL))); m = np.isin(c_.w[z], np.array([*de] or [-1])) & (vx[c_.w[z]] == 0)
    for i in z[m]:
        w, co = int(c_.w[i]), int(coin[i]); x = de[w]
        if co in deja or (w in des and b.s0[i] <= des[w][0]): continue
        if C.b.execute(f"SELECT 1 FROM copies WHERE coin = ? AND wallet IN ({','.join('?' * len(x[3]))})", (co, *(vraie(y) for y in x[3]))).fetchone(): continue
        if 'S' in FL:                                        # une personne dont nos copies finies ont deja perdu KS mises : on n'achete plus avec elle
            k0 = vraie(x[3][0]); gr = P_.get(k0, k0); perdu = sum(y[0] - .02 for y in copies if y[7] < b.s0[i] and (P_.get(int(uk[y[4]]), int(uk[y[4]])) == gr or de.get(y[4]) is x))
            if perdu <= -KS: evites.append((float(res[i]), co)); continue
        deja.add(co); copies.append((float(res[i]), x[0], x[1], len(x[3]), w, co, jour, float(fin[i]), float(b.s0[i]), float(vraie(x[3][0])), float(x[2])))  # + bloc de l'achat, un wallet de la personne et son gain moyen de la semaine
    for s_, co_, w_, n_, t_, tk_, gain_ in VU:
        if T_ <= s_ < T_ + H and co_ not in {y[5] for y in copies}:
            kw = int(uk[w_]); ch = P_.get(kw, kw); g_ = inv.get(ch, [kw]); av_ = [y for y in g_ if C.b.execute("SELECT 1 FROM copies WHERE wallet=? LIMIT 1", (y,)).fetchone()]; d_ = {}
            for c__, h_ in C.b.execute(f"SELECT coin, gain FROM copies WHERE wallet IN ({','.join('?' * len(av_[:900]))}) ORDER BY debut", av_[:900]).fetchall(): d_.setdefault(c__, h_)
            nn = len(d_); tt = round(k.note(nn, sum(d_.values()), sum(y * y for y in d_.values())), 2) if nn else 0; li = C.b.execute("SELECT payeur, quand FROM liens WHERE cle=?", (kw,)).fetchall(); pay = [C.b.execute("SELECT COUNT(*) FROM liens WHERE payeur=?", (y[0],)).fetchone()[0] for y in li]; pf = [C.b.execute("SELECT 1 FROM plateformes WHERE cle=?", (y[0],)).fetchone() is not None for y in li]; prem = C.b.execute("SELECT COUNT(*) FROM copies WHERE wallet=?", (kw,)).fetchone()[0]
            dedans = [x for x in bons if any(vraie(z_) in g_ for z_ in x[3])]
            print("MANQUE", ORDRE, jour, (T_ - jour * 432000) // H, f"gain {gain_:+.2f} simulation n {n_} t {t_} wallets {tk_} | wallet {kw} copies de lui {prem} suivi {w_ in de} neuf {vx[w_] == 0} | son groupe {len(g_)} comptes, {len(av_)} avec copies, n {nn} t {tt} bon {len(dedans)} | payeurs {[(a_, b_, c_c) for a_, b_, c_c in zip([y[0] for y in li], pay, pf)]} | coin deja {co_ in deja}", flush=True)
    # l'heure suivante, le bot etudie des comptes
    reste = BUDGET * H // 16628; suivis = [vraie(w) for x in bons for w in x[3]]; av = len(debuts)
    for w in suivis + [vraie(w) for w in a_ch]:
        x = w
        for niveau in range(3):
            if not x: break
            if x not in debuts:
                if not reste: break
                debuts[x] = etudier(x, niveau, T_ + H); neufs_debuts.append((x, debuts[x][0] or "", debuts[x][1])); reste -= 1
            x = debuts[x][0]
        if not reste: break
    liste.append((len(bons), sum(vx[w] == 0 for w in de), len(a_ch), len(debuts) - av, surveilles)); T_ += H
x = np.array([y[0] for y in copies]); jx = np.array([y[6] for y in copies]); JR = range(E, EF + 1); nw = np.array([y[3] for y in copies]); f = lambda h: f"{len(h):4} copies {h.mean() if len(h) else 0:+6.1%} ± {1.645 * h.std() / max(1, len(h)) ** .5:5.1%} total {h.sum():+6.1f}"
print(f"vrai carnet, {BUDGET} comptes par heure, {MINI} copies et plus, {ORDRE} d abord : {f(x)} | jours gagnants {sum(x[jx == e].sum() > 0 for e in JR)}/{len(JR)} | " + " ".join(f"{x[jx == e].mean() if (jx == e).any() else 0:+.0%}({(jx == e).sum()})" for e in JR), f"; {time.time() - t0:.0f} s ; liens donnes par le service {lies_s} pour {vus_s} wallets, {lies_e} par les envois de {prometteurs} comptes prometteurs au plus, {lies_o} par les envois de {vus_o} wallets actifs"); print("   achats evites :", len({y[1] for y in evites}), "total", round(sum({y[1]: y[0] for y in evites[::-1]}.values()), 1)); print("   un seul wallet connu :", f(x[nw == 1]), "; plusieurs :", f(x[nw > 1]), "; wallets relies en direct :", nliens)
print("toutes les 26 h (bonnes personnes, leurs wallets neufs, a chercher, comptes etudies) :", [tuple(map(int, y)) for y in liste[::26]])
if not os.environ.get('COURT') and len(MES) > 4 and BUDGET == int(CONFIGS[0][0]) and MINI == int(CONFIGS[0][1]):
    Z = np.load(MES[4]); X = Z["X"]; moi = {(y[5], y[6]) for y in copies}; ez = Z["e"]
    for v in (0, 1, 3, 4):
        m = (Z["var"] == v) & (ez >= E) & (ez <= EF) & (Z["vw"] == 0) & (Z["n"] >= 10) & (Z["t"] >= np.where(Z["tk"] >= 2, 2.5, 3)); i = np.flatnonzero(m); i = i[np.lexsort((Z["s"][i], Z["c"][i]))]; i = i[np.r_[True, Z["c"][i][1:] != Z["c"][i][:-1]]] if len(i) else i; h = Z["g"][i]; s = {(int(co), int(e)) for co, e in zip(Z["c"][i].astype("i8"), ez[i])}
        print(f"  imite3 var {v} : {f(h)} | " + " ".join(f"{h[ez[i] == e].mean() if (ez[i] == e).any() else 0:+.0%}({(ez[i] == e).sum()})" for e in JR), f"; communes {len(s & moi)}")
np.save(f"essai/neuf_{E}_{EF}_{BUDGET}_{MINI}_{ORDRE}_{H}.npy", np.array(copies)); sys.stdout.flush(); C.b.close(); import shutil; shutil.rmtree(d); places.release(); os._exit(0)
