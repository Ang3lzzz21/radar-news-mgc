#!/usr/bin/env python3
"""Essai provisoire : où sont les actions du S&P 500 dans leur canal d'écart-type
de 2500 séances (Std Dev Channel de leojez, réglages de la capture)."""

import math
import time

import tortues as T

LONGUEUR = 2500
HAUT = (1, 2)   # Upper Deviation +1 et +2
BAS = (3, 4)    # Lower Deviation -1 et 2- : 3 et 4 écarts-types sous la droite


def fr(x, d=2):
    return f"{x:.{d}f}".replace(".", ",").replace("-", "−")


def main():
    t0 = time.time()
    noms = T.lire_univers()
    symboles = sorted(noms)
    journal = []
    donnees = T.charger_yahoo(symboles, journal, periode="10y")
    duree = time.time() - t0
    lignes, courts = [], 0
    for s, b in donnees.items():
        if len(b) < LONGUEUR:
            courts += 1
            continue
        milieu, ecart, pente = T.canal([x["c"] for x in b], LONGUEUR)
        if ecart <= 0:
            continue
        c, bas = b[-1]["c"], b[-1]["l"]
        pente_an = pente * 252 / milieu * 100 if milieu > 0 else math.nan
        lignes.append({"s": s, "z": (c - milieu) / ecart, "zb": (bas - milieu) / ecart, "c": c, "m": milieu,
                       "e": ecart, "p": pente_an, "d": b[-1]["d"]})
    print(f"{len(donnees)} cours lus sur {len(symboles)} en {duree:.0f} s. {len(lignes)} actions ont 2500 séances "
          f"ou plus ; {courts} sont trop récentes. Dernière séance : {max(l['d'] for l in lignes)}.")
    for j in journal[:5]:
        print("  " + j)

    z = sorted(l["z"] for l in lignes)
    zones = [("au-dessus de +2", lambda v: v > 2), ("entre +1 et +2", lambda v: 1 < v <= 2),
             ("entre −3 et +1", lambda v: -3 <= v <= 1), ("entre −4 et −3", lambda v: -4 <= v < -3),
             ("sous −4", lambda v: v < -4)]
    print("Position du cours dans le canal (en écarts-types) : " + " ; ".join(
        f"{nom} : {sum(1 for v in z if f(v))}" for nom, f in zones))
    print(f"Médiane : {fr(z[len(z) // 2])} ; droite qui monte : {sum(1 for l in lignes if l['p'] > 0)} actions sur {len(lignes)}.")

    def ligne(l):
        n3, n4 = l["m"] - BAS[0] * l["e"], l["m"] - BAS[1] * l["e"]
        p = "n/d" if math.isnan(l["p"]) else fr(l["p"], 1) + " %/an"
        return (f"  {l['s']} ({noms.get(l['s'], '')[:28]}) : cours {T.nombre(l['c'])}, position {fr(l['z'])}, "
                f"plus bas du jour {fr(l['zb'])} ; −3 = {T.nombre(n3)}, −4 = {T.nombre(n4)} ; milieu {T.nombre(l['m'])}, pente {p}")

    touche = sorted((l for l in lignes if l["zb"] <= -BAS[0]), key=lambda l: l["zb"])
    print(f"\nDans le niveau bas (plus bas du jour sous −3) : {len(touche)}")
    for l in touche[:15]:
        print(ligne(l))
    print("\nLes 12 plus près du bas du canal :")
    for l in sorted(lignes, key=lambda l: l["z"])[:12]:
        print(ligne(l))
    print("\nLes 6 plus haut dans le canal :")
    for l in sorted(lignes, key=lambda l: -l["z"])[:6]:
        print(ligne(l))
    print(f"\nDurée totale : {time.time() - t0:.0f} s.")


if __name__ == "__main__":
    main()
