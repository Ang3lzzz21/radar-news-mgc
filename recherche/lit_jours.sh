#!/bin/bash
# Lit tous les echanges de pump.fun, jour par jour (une epoque, environ 26 h), dans l'archive publique Old Faithful.   bash lit_jours.sh E1 E2
# Une seule lecture a la fois : l'archive est offerte par une association, on ne la bouscule pas.
cd "$(dirname "$0")" || exit 1
for e in $(seq $1 $2); do
  [ -f dec/e$e.virt ] && continue
  until [ -s r_$e.raw ]; do  # la table des blocs ; absente tant que le jour n'est pas en ligne
    curl -sS -f -m 60 -o r_$e.raw.tmp https://files.old-faithful.net/$e/epoch-$e-slot-ranges.raw && [ $(stat -c %s r_$e.raw.tmp) = 5184000 ] && mv r_$e.raw.tmp r_$e.raw || sleep 180
  done
  for essai in 1 2 3 4 5 6 7 8; do nice ./lit_epoque $e r_$e.raw dec/e$e 12 >> dec/e$e.log 2>&1; [ -f dec/e$e.fini ] && break; sleep $((essai * 60)); done  # reprend ou il s'etait arrete
  [ -f dec/e$e.fini ] && ./juge ranger $e && ./juge virtuel $e && touch dec/e$e.virt && rm -f dec/e${e}_w.bin && env/bin/python outils/serre.py serrer $e-$e || { echo "jour $e : echec, voir dec/e$e.log"; exit 1; }
  echo "$(date -u +%T) jour $e lu"
done
