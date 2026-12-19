# Radar news MGC1!

Un petit bot qui surveille les news qui font bouger l'or (contrat Micro Gold Futures, MGC1!, COMEX) et vous les envoie sur **Telegram**, environ toutes les 5 minutes. Il tourne gratuitement sur GitHub Actions : rien à installer sur votre ordinateur.

## Sources surveillées

- **Google News** : prix de l'or et futures, Fed, CPI, PCE, emploi. Seulement les médias reconnus (Reuters, Bloomberg, CNBC, Kitco, WSJ, MarketWatch…).
- **Google News en français** : cours de l'or.
- **FinancialJuice** et **investingLive** : fils de news de marché en direct.
- **Kitco** et **FXStreet**, par Google News.

Reddit n'est pas inclus : il bloque les serveurs de GitHub.

## Mise en route (environ 10 minutes)

1. **Créez votre bot Telegram.** Dans Telegram, cherchez **@BotFather**, envoyez `/newbot`, puis choisissez un nom. BotFather vous donne un **token** qui ressemble à `123456789:ABC...`. Gardez-le secret : ne le collez dans aucune conversation.
2. **Ouvrez la conversation avec votre nouveau bot** et appuyez sur **Démarrer**. Sinon, il n'a pas le droit de vous écrire.
3. **Trouvez votre identifiant Telegram.** Écrivez à **@userinfobot** : il répond avec votre `Id` (un nombre).
4. **Ajoutez les deux secrets dans GitHub.** Dans ce dépôt : **Settings**, puis **Secrets and variables**, puis **Actions**, puis **New repository secret** :
   - `TELEGRAM_BOT_TOKEN` : le token de l'étape 1
   - `TELEGRAM_CHAT_ID` : l'identifiant de l'étape 3
5. **Testez.** Onglet **Actions**, puis **Radar news MGC1**, puis **Run workflow**. Choisissez `test` et validez. Vous devez recevoir un message sur Telegram en moins d'une minute.

Ensuite, le bot tourne tout seul. Au premier passage, il envoie « Radar news MGC1! en marche », puis seulement les nouvelles news.

## Les niveaux d'alerte

| Niveau | Quand |
| --- | --- |
| 🔴 Majeur | Une news sur l'or avec un mouvement fort : record, surges, plunges, crash… |
| 🟠 Important | Une news sur l'or, ou un gros événement macro ou géopolitique : Fed, CPI, emploi, guerre, tarifs… |
| ⚪ Info | Le reste. Pas envoyé par défaut. |

**Recevoir seulement les news majeures :** Settings, puis Secrets and variables, puis Actions, onglet **Variables**, puis **New repository variable** : nom `NIVEAU_MIN`, valeur `3`. Pour revenir au réglage par défaut, mettez `2` ou supprimez la variable.

**Voir ce que le bot lit :** onglet Actions, puis Radar news MGC1, puis Run workflow, et choisissez `diagnostic`. Le détail des titres de chaque source s'affiche dans le journal du passage.

**Mettre en pause :** onglet Actions, puis Radar news MGC1, puis le menu `···`, puis **Disable workflow**.

## Limites

- GitHub lance le bot toutes les 5 minutes **au mieux**. Les passages ont souvent quelques minutes de retard, parfois plus aux heures chargées.
- **X (Twitter) n'est pas inclus** : son API est payante. Pour X, activez la cloche (notifications) sur @FirstSquawk, @DeItaone et @financialjuice dans l'application X.
- Le tri se fait par mots-clés : il peut laisser passer du bruit ou rater une news. Les titres sont surtout en anglais.
- Dépôt **privé** : le forfait GitHub gratuit donne 2 000 minutes d'Actions par mois. Il faut alors espacer les passages (`*/30` dans `.github/workflows/radar.yml`). En dépôt public, les minutes sont illimitées.
- Le fichier `etat/notifiees.json` garde la liste des news déjà envoyées, pour ne jamais les envoyer deux fois. Le bot le met à jour lui-même.

Ce bot ne donne aucun conseil d'investissement : vérifiez toujours la source avant de trader.

## Atelier d'investissement

`outils/atelier-investissement.html` est une page à part, sans lien avec le bot : elle s'ouvre dans n'importe quel navigateur, sans rien installer. Elle contient trois outils :

- **Position** : combien d'actions ou de contrats prendre selon votre capital, votre risque, votre entrée et votre stop, avec le ratio gain/risque et les niveaux à 1, 2 et 3 R. Pour toutes les actions, les ETF, la crypto et les futures (MES, MNQ, MGC, GC, CL…).
- **Risque** : 2 000 séries de trades simulées pour voir ce que votre taux de réussite et votre risque par trade peuvent faire au compte.
- **Croissance** : ce que devient un placement avec des versements mensuels, des frais de gestion et l'inflation.

Vos valeurs restent enregistrées dans votre navigateur. Ce sont des calculs indicatifs, pas un conseil en placement.

## Scanner des Tortues

`tortues.py` applique la stratégie des **Tortues** (Richard Dennis, 1983) aux **503 actions du S&P 500** et à votre liste perso. Il vous écrit sur Telegram quand une action atteint son niveau d'entrée, puis quand elle touche sa sortie ou son stop. Il passe toutes les 30 minutes pendant la séance de New York, du lundi au vendredi, avec les mêmes secrets Telegram que le radar.

### Les règles

| | Système 1 | Système 2 |
| --- | --- | --- |
| Entrée (achat) | le cours dépasse le **plus haut des 20 dernières séances** | le cours dépasse le **plus haut des 55 dernières séances** |
| Sortie | le cours passe sous le **plus bas des 10 dernières séances** | le cours passe sous le **plus bas des 20 dernières séances** |
| Filtre | cassure sautée si la précédente (achat ou vente) aurait été gagnante | aucun |

- **N** : l'écart moyen d'une séance (ATR sur 20 jours), en dollars.
- **Stop** : 2 N sous l'entrée.
- **Ajouts** : une unité de plus tous les ½ N au-dessus de l'entrée, jusqu'à 4 unités.
- **Unité** : un mouvement de 1 N doit coûter 1 % de votre capital (variable `CAPITAL` ci-dessous).

Le scanner rejoue chaque action sur un an pour savoir si une cassure est une vraie entrée : pas d'alerte si un trade est déjà en cours, ni quand le filtre du système 1 la saute.

### Exemple de message (chiffres fictifs)

```
🐢 Tortues : 1 nouveau signal
🟢 ABC · Exemple Corp
S2 (55 j) : entrée 152,40 · stop 144,10 · sortie sous 139,80
S1 (20 j) : entrée 152,40 · stop 144,10 · sortie sous 146,25
Cours 153,10 $ · N 4,15 $ · ajout tous les 2,08 $ · 1 unité = 60 actions
```

Plus tard, si l'action touche sa sortie : `✅ ABC S1 · plus bas de 10 jours cassé à 161,30 $ · +5,8 % depuis l'entrée du 18/12`.

### Mise en route

1. Les secrets `TELEGRAM_BOT_TOKEN` et `TELEGRAM_CHAT_ID` du radar suffisent : rien à ajouter.
2. **Testez** : onglet Actions, puis **Scanner Tortues**, puis **Run workflow**, et choisissez `test`. Vous recevez un message avec les signaux des deux dernières séances, et l'un d'eux en détail avec la façon de le lire.
3. Ensuite, il tourne tout seul. Au premier passage, il envoie « Scanner des Tortues en marche », puis seulement les nouveaux signaux.

**Voir ce que le scanner trouve, sans rien envoyer :** Run workflow, puis `diagnostic`. Le journal du passage affiche les signaux et le bilan des trades fictifs sur un an pour chaque système : % de gagnants, gain et perte moyens, espérance par trade en R (R = le risque de 2 N), et les trades encore en cours.

### Réglages

Dans Settings, puis Secrets and variables, puis Actions, onglet **Variables**, puis **New repository variable** :

| Variable | Valeur | Effet |
| --- | --- | --- |
| `CAPITAL` | `25000` | Ajoute la taille d'une unité à chaque signal. |
| `TORTUES_SYSTEMES` | `2` | Seulement les cassures de 55 jours (moins de signaux, tendances plus longues). `1` pour les 20 jours seulement. Par défaut : les deux. |
| `TORTUES_SENS` | `les deux` | Ajoute les ventes à découvert : cassure du plus bas de 20 ou 55 jours. Par défaut : achats seulement. |
| `TORTUES_UNIVERS` | `perso` | Ne suit que votre liste perso, sans le S&P 500. |

**Votre liste perso :** ajoutez vos symboles dans `listes/perso.txt`, un par ligne, au format Yahoo Finance : `SHOP.TO` pour la Bourse de Toronto, `QQQ` pour un ETF, `BTC-USD` pour une crypto.

### Limites

- Les cours viennent de **Yahoo Finance**, un service gratuit et non officiel : ils peuvent avoir quelques minutes de retard, et Yahoo peut bloquer un passage. Le suivant réessaie.
- Une alerte arrive jusqu'à 30 minutes après la cassure, parfois plus quand GitHub prend du retard. Pendant la séance, la cassure est mesurée sur le plus haut du jour, et le cours peut redescendre sous le niveau avant la clôture : regardez le graphique avant d'agir.
- La liste du S&P 500 date de décembre 2026. Pour la mettre à jour, remplacez `listes/sp500.csv`.
- Actions canadiennes : prix et N en dollars canadiens. Crypto : vérifiée seulement pendant les heures du scanner, en semaine.
- Le bilan sur un an est fictif : il ne compte ni frais ni glissement, et ne garantit rien pour la suite. Ce scanner ne donne aucun conseil d'investissement.
- Le fichier `etat/tortues.json` garde la liste des signaux déjà envoyés. Le scanner le met à jour lui-même.
