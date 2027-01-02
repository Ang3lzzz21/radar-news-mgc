# Consignes pour Claude

Ce dépôt contient deux projets sans lien entre eux :

- **les news et les actions** : `radar.py`, `canal.py`, `outils/`, `etat/`. N'y touche pas quand tu travailles sur les meme coins ;
- **le copieur de meme coins** : tout le reste. `README.md` l'explique à la personne qui l'utilise. Ce fichier explique comment y travailler, et `recherche/LISEZMOI.md` comment vérifier une idée sur le passé.

## Parler à la personne

- Français simple, « tu », réponses courtes, sans jargon. Elle n'est pas forcément technique et lit souvent sur un téléphone.
- Fais toi-même tout ce qui peut l'être. Demande-lui seulement ce qui lui revient : l'argent, les accès, ce qui devient public. Une seule action à la fois.
- Dis les mauvais résultats aussi clairement que les bons. Si un chiffre déjà donné était faux, dis-le et corrige-le.
- Ne promets rien. Dis toujours sur combien d'achats et de jours repose un résultat.

## Argent et sécurité

- Ne demande et n'accepte jamais dans la conversation une clé privée, une phrase secrète, un mot de passe, un code de banque ou un token. N'en écris jamais dans un fichier, un commit ou une réponse.
- Tout commence en argent fictif. Seule la personne allume le vrai argent, depuis Telegram (`/argent`, puis `OUI`), et le bot ne le propose qu'après un essai gagnant. N'assouplis pas cette protection.
- Pendant tes tests : des prix demandés à Jupiter, jamais un ordre signé ni envoyé.
- Services gratuits. Demande avant toute dépense. Respecte leurs limites : pas de comptes en plus pour les contourner, pas de lecture automatique du site ou de l'application de fomo ou de pump.fun.
- Ne crée jamais de coin, et n'en pousse jamais un pour le revendre à d'autres.

## Si ce dépôt est une copie

Qui contrôle le dépôt contrôle le serveur, donc l'argent qui s'y trouve. Avant d'installer quoi que ce soit :

1. mets l'adresse de la copie dans `serveur.sh` (`DEPOT` et `BRANCHES`) et dans le texte d'installation du README ;
2. vérifie que plus rien ne se met à jour depuis le dépôt d'origine ;
3. utilise un bot Telegram et un serveur à soi, jamais ceux de quelqu'un d'autre.

## Le code

| Fichier | Rôle |
|---|---|
| `copieur.py` | Le programme principal : suit dix traders au plus, copie leurs achats et leurs ventes, tient les comptes |
| `carnet.py` | Programme à part : note ce que rapporterait la copie de chaque wallet de pump.fun, relie les wallets d'une même personne, et refait sans cesse la liste des bonnes personnes |
| `preuves.py` | Copie les personnes trouvées par le carnet (messages 🧪), avec un argent fictif à part |
| `chercheur.py` | Cherche de nouveaux traders, jour et nuit |
| `lancements.py` | Achète les coins d'une équipe qui en lance un presque chaque lundi et jeudi |
| `argent.py` | Vrai argent : wallet du bot, signatures, virements |
| `avis.py` | Annonces en direct de Solana |
| `telecommande.py` | Commandes Telegram : `/bilan`, `/traders`, `/argent`, `/stop`, `/vendre`, `/retirer` |
| `serveur.sh` | Installation et mise à jour du petit serveur |
| `listes/` | Traders de départ, candidats, et ce que le carnet sait déjà (`carnet.xz`) |

- Python 3.11 ou plus, **bibliothèque standard seulement** : le serveur a 1 processeur, 512 Mo de mémoire et 10 Go de disque.
- Tests : `pip install pytest pyflakes`, puis `python3 -m pytest -q -p no:cacheprovider test_*.py` (plusieurs minutes : lance les fichiers en parallèle) et `python3 -m pyflakes *.py`.
- Le serveur prend la dernière version de la branche entre 00:00 et 06:00 UTC. **Un push part donc en production la nuit suivante** : tous les tests doivent passer avant.
- Code et commentaires en français. Un commentaire dit pourquoi, pas quoi.

## Comment le bot choisit qui copier

- On juge une **personne**, pas un wallet : deux wallets vont ensemble quand l'un a payé le premier virement de l'autre (0,05 SOL ou plus).
- Sur les sept derniers jours : au moins 10 coins, et un t de Student d'au moins 3 (3,5 si on ne lui connaît qu'un wallet). Ces réglages sont en haut de `carnet.py`.
- On copie seulement ses wallets de moins de huit jours, et ses achats de 0,08 SOL ou plus. On n'achète pas si le prix a déjà pris 15 %.
- On revend quand elle revend, ou tout à ×3, ou après trois jours. Le carnet, lui, note une copie au bout de trois heures au plus. Après quatre mises perdues, on ne copie plus cette personne.
- Le vrai argent n'est proposé qu'après 30 copies fictives, sur trois jours au moins, avec 5 % de gain moyen.

## Ce qui a été mesuré

- Une copie part environ 3 secondes après l'achat du trader, à 1 % près du prix calculé.
- Il faut retirer environ 3 points par copie pour les frais et l'écart de prix.
- Limites gratuites de Solana, par 10 secondes : `getBlock` 6, `getTransaction` 10, `getSignaturesForAddress` 10, `getMultipleAccounts` 50. Après un refus 429, attendre 11 secondes. SQD : 20 questions par 10 secondes, avec un `User-Agent`.
- Les bons jours d'une personne durent peu : une liste vieille d'un jour ou deux rapporte déjà deux fois moins.
- Plus la preuve (t) est forte, plus une copie rapporte. Revendre quand le trader revend reste la meilleure de toutes les sorties essayées.

## Méthode

1. Écris l'idée **et ce qui la ferait accepter ou rejeter avant** de regarder les chiffres (`recherche/journal.txt`).
2. Juge-la sur des jours que tu n'as jamais regardés, avec au moins deux périodes différentes.
3. Compte tout : les achats perdants, les coins morts, les wallets qui n'ont servi qu'une fois, les frais.
4. Ne juge jamais une équipe sur ses seules réussites : retrouve d'abord tous ses coins.
5. N'utilise que ce que le bot pouvait savoir à ce moment-là.
6. Donne la marge d'erreur. Moins de cent copies ne prouvent presque rien.
7. Quand un résultat est très beau, cherche d'abord l'erreur.

## Déjà essayé, sans succès

- Suivre une liste fixe de gagnants : les 40 plus réguliers de décembre ne gagnaient rien en novembre (+0,5 ± 5 %). Seule une liste refaite sans cesse marche.
- Copier les groupes d'amis qui achètent les mêmes petits coins : −12 à −20 %.
- Copier les wallets tout neufs qui misent très gros : −13 à −28 %.
- Acheter les coins relancés sous le même nom : −4 à −16 %.
- Acheter les coins montés d'un coup par une équipe : aucun bon moment.
- Faire apprendre par la machine quels achats copier : raté sur les deux périodes de contrôle.
- Chercher sur les deux autres sites de lancement : 185 000 achats relus, rien à copier.
- Faire une pause après une série de pertes : les copies sautées gagnaient autant que les autres.
- Varier la mise selon le risque, ou exiger 10 % de gain moyen dans la semaine : pas mieux.
- Arrêter de copier quelqu'un après une ou deux mises perdues : trop tôt ; quatre, c'est mieux.

## Où on en est (2 janvier 2027)

Gain moyen par copie après 3 points de frais, avec les réglages publiés, et ce que 100 $ seraient devenus (mises de 3 %, dix copies à la fois au plus) :

| Jours | Copies | Gain moyen | 100 $ |
|---|---|---|---|
| 10 au 19 octobre | 246 | +7 % | 156 $ |
| 19 au 27 octobre | 12 | −3 % | 96 $ |
| 28 octobre au 5 novembre | 4 | −38 % | 98 $ |
| 5 au 12 novembre | 255 | 0 % | 89 $ |
| 13 au 21 novembre | 34 | +15 % | 114 $ |
| 21 novembre au 3 décembre | 61 | +36 % | 176 $ |
| 3 au 9 décembre | 605 | +17 % | 818 $ |
| 9 au 20 décembre | 129 | +15 % | 174 $ |
| 20 au 29 décembre | 96 | +17 % | 158 $ |
| 30 décembre au 1er janvier | 7 | −20 % | 96 $ |

- La semaine du 3 au 9 décembre est exceptionnelle : ne compte pas dessus.
- Par tranche de cinq jours, 100 $ donnent 124 $ au milieu, et une fois sur trois une perte.
- Décembre et une partie de novembre ont servi à choisir les réglages : ces chiffres sont sans doute trop beaux. Les jours qui n'ont servi qu'à vérifier (10 octobre au 5 novembre, 13 au 21 novembre) donnent 296 copies à +7 %, et celles que les réglages écartent font 0 %.
- **Rien n'est encore prouvé en direct** : pas de vrai argent pour l'instant.
