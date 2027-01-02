#!/bin/bash
# Fait tourner le carnet du bot (le vrai carnet.py) sur les jours E1 a E2, heure par heure, sans rien lui montrer de l'avenir.   bash rejoue.sh NOM E1 E2
# Les jours E1-9 a E2 doivent etre lus. Rejouer les periodes dans l'ordre du temps (voir LISEZMOI.md, « Pieges »).
cd "$(dirname "$0")" || exit 1; n=$1; e1=$2; e2=$3; b=${4:-$((e1 - 9))}; P="nice -n 3 env/bin/python -W ignore"; set -e
$P outils/serre.py ouvrir $b-$e2
bash etape_tous.sh $n $(seq $b $e2)                                                        # le prix de chaque copie possible
$P outils/serre.py serrer $b-$e2
$P outils/histoire_wallet.py essai/hist_$n.npz dec/$n:$b-$e2                               # depuis quand chaque wallet trade
$P outils/joindre_hist.py essai/hist_$n.npz
FIN=$((e1 * 432000)) $P outils/depart4.py dec/$n essai/avant_$e1.npz                       # ce que le carnet savait deja au debut
$P outils/vide.py $e1
$P outils/fusion4.py essai/avant_$e1.npz essai/vide_$e1 essai/avant_$e1.xz | grep "personnes avec"
COURT=1 $P essai/rejoue_arret.py $e1-$e2 dec/$n essai/avant_$e1.xz 400:5:actifs+vf20pWS4 > essai/rejoue_$n.txt 2>&1 || { tail -5 essai/rejoue_$n.txt; exit 1; }
grep "^vrai" essai/rejoue_$n.txt | cut -c1-330; rm -f dec/${n}_*.bin essai/avant_$e1.npz essai/hist_$n.npz
