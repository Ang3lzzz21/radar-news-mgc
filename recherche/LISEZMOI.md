# Vérifier une idée sur le passé

Ces outils relisent tous les échanges de pump.fun dans l'archive publique et gratuite de Solana (Old Faithful), puis font tourner le vrai code du bot (`carnet.py`) sur ces jours-là, heure par heure. Ils ont été écrits pour aller vite, pas pour être beaux.

**Ce qu'il faut :** 16 Go de mémoire, 4 processeurs, 40 Go de disque libres, Rust (`cargo`), Python 3.11 ou plus, et l'accès à `files.old-faithful.net`, `crates.io` et `pypi.org`.

## Étapes

Un « jour » est ici une époque de Solana : 432 000 blocs, environ 26 heures. Elle est en ligne environ 7 heures après sa fin.

```
bash prepare.sh                    # une seule fois
bash lit_jours.sh 1114 1131        # 20 à 40 minutes et environ 300 Mo par jour
bash rejoue.sh essai1 1123 1131    # il faut avoir lu les 9 jours d'avant ; 45 minutes pour 8 jours
cd essai && ../env/bin/python nouveau.py 1123_1131
```

Date d'un bloc autour de décembre 2026, en secondes Unix : `1798656574 + (bloc − 487900000) × 0,2165`. L'époque E commence au bloc E × 432000.

## Lire les résultats

`rejoue.sh` donne deux lignes, avec les gains bruts : d'abord les réglages d'avant janvier (t de 2,5, ou 3 pour un wallet seul), puis ceux du bot publié (3, ou 3,5), marqués `N`. Les scripts d'analyse retirent 3 points par copie pour les frais :

- `nouveau.py E1_E2` : les deux réglages, jour par jour ;
- `par_seul.py "E1_E2 E3_E4"` : wallets seuls et équipes, nombre de coins, nombre de wallets ;
- `tranches.py "E1_E2 E3_E4"` : le gain selon le nombre de coins, de wallets, le gain de la semaine et la preuve ;
- `seuils.py "E1_E2 E3_E4"` : ce que seraient devenus 100 $ selon les seuils.

Chaque copie est gardée dans `essai/neuf_E1_E2_….npy` : gain, t, coins, nombre de wallets, wallet, coin, jour, bloc de fin, bloc d'achat, personne, gain moyen de la semaine.

## Pièges

Chacun a déjà donné de faux résultats.

- **Mémoire au départ.** Le carnet connaît toujours les sept jours d'avant. La ligne « personnes avec … wallets et … copies » doit donner des milliers de personnes, jamais zéro.
- **Vieux wallets.** Le bot ne copie que les wallets récents. `essai/hist_tout.npz` retient depuis quand chaque wallet trade : rejoue les périodes dans l'ordre du temps, et méfie-toi des premières, où cette histoire est encore courte.
- **Wallets qui n'ont servi qu'une fois.** Les oublier rend tout trop beau : garde `etape_tous.sh`, qui les prend tous.
- **Regarder l'avenir.** Le lien entre deux wallets ne compte qu'à partir du moment où le virement a eu lieu.
- **Trop à la fois.** Un seul rejeu à la fois sur 16 Go, une seule lecture de l'archive à la fois.
- **Script modifié pendant qu'il tourne.** Bash lit le fichier au fur et à mesure : copie-le d'abord.

## Fichiers

- `moisson/` : deux programmes en Rust. `main.rs` lit l'archive ; `bin/juge.rs` calcule ce qu'aurait donné chaque copie.
- `outils/` : mise en forme des données, mémoire de départ, liens entre wallets, compression.
- `essai/rejoue_arret.py` : le rejeu. Il utilise le vrai `carnet.py` du dépôt, donc une modification du bot se teste directement.
- `journal.txt` : toutes les idées et leurs verdicts, dans l'ordre. C'est long, et des chiffres du début sont corrigés plus loin : cherche « ERREUR » et « VERDICT ».
