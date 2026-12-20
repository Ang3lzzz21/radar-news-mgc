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
| 🔴 Majeur | Une news sur l'or avec un mouvement fort (record, surges, plunges, crash…), ou un très gros événement : décision de la Fed, publication du CPI, du PCE ou de l'emploi américain, attaque ou guerre. |
| 🟠 Important | Les autres news sur l'or, les discours de la Fed, les annonces de chiffres à venir, les tarifs et sanctions… Pas envoyé par défaut. |
| ⚪ Info | Le reste. Jamais envoyé. |

Par défaut, le bot n'envoie que les news **🔴 Majeur**.

**Recevoir aussi les news importantes :** Settings, puis Secrets and variables, puis Actions, onglet **Variables**, puis **New repository variable** : nom `NIVEAU_MIN`, valeur `2`. Pour revenir aux news majeures seulement, mettez `3` ou supprimez la variable.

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

`tortues.py` applique la stratégie des **Tortues** (Richard Dennis, 1983) aux **503 actions du S&P 500** et à votre liste perso. Il vous écrit sur Telegram quand une action atteint son niveau d'entrée, puis quand elle touche sa sortie ou son stop. Il vous prévient aussi quand une action touche le bas de son **canal de régression** de 10 ans (voir plus bas). Il passe toutes les 30 minutes pendant la séance de New York, du lundi au vendredi, avec les mêmes secrets Telegram que le radar.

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
2. **Testez** : onglet Actions, puis **Scanner Tortues**, puis **Run workflow**, et choisissez `test`. Vous recevez les signaux des deux dernières séances, l'un d'eux en détail avec la façon de le lire, puis les actions dans le niveau du canal de régression, avec une alerte en exemple.
3. Ensuite, il tourne tout seul. Au premier passage, il envoie « Scanner des Tortues en marche », puis seulement les nouveaux signaux.

**Voir ce que le scanner trouve, sans rien envoyer :** Run workflow, puis `diagnostic`. Le journal du passage affiche les signaux et le bilan des trades fictifs sur un an pour chaque système : % de gagnants, gain et perte moyens, espérance par trade en R (R = le risque de 2 N), et les trades encore en cours. Il affiche aussi les actions les plus basses dans leur canal de régression.

### Canal de régression

Le scanner calcule aussi, pour chaque action, le **canal d'écart-type** de l'indicateur « Std Dev Channel » de leojez sur TradingView, avec vos réglages : longueur 2500, source clôture.

- **La ligne du milieu** : la droite qui suit au mieux les 2500 dernières clôtures, soit environ 10 ans en graphique journalier. C'est la tendance de fond.
- **Les lignes −3 et −4** : 3 et 4 écarts-types sous la droite. L'écart-type, c'est la distance habituelle entre le cours et la droite.

Vous recevez une alerte quand le plus bas du jour d'une action touche sa ligne −3, puis une autre si elle touche sa ligne −4. Pour une même ligne, il n'y a pas de nouvelle alerte tant que l'action n'est pas remontée d'au moins un écart-type : vous n'êtes pas prévenu chaque jour pendant qu'elle reste dans le niveau.

Exemple (chiffres fictifs) :

```
🎯 ABC · Exemple Corp · ligne −3 touchée
Cours 186,40 $ · plus bas du jour 184,57 $
Ligne −3 : 185,79 · ligne −4 : 179,66 · milieu : 204,17
Pente de la droite : +7,0 % par an · position −2,90 écarts-types
```

Seules les actions qui ont au moins 2500 séances d'historique ont un canal : environ 470 sur 500 dans le S&P 500.

### Réglages

Dans Settings, puis Secrets and variables, puis Actions, onglet **Variables**, puis **New repository variable** :

| Variable | Valeur | Effet |
| --- | --- | --- |
| `CAPITAL` | `25000` | Ajoute la taille d'une unité à chaque signal. |
| `TORTUES_SYSTEMES` | `2` | Seulement les cassures de 55 jours (moins de signaux, tendances plus longues). `1` pour les 20 jours seulement. Par défaut : les deux. |
| `TORTUES_SENS` | `les deux` | Ajoute les ventes à découvert : cassure du plus bas de 20 ou 55 jours. Par défaut : achats seulement. |
| `TORTUES_UNIVERS` | `perso` | Ne suit que votre liste perso, sans le S&P 500. |
| `CANAL_ECARTS` | `2,3` | Les lignes du bas du canal qui déclenchent une alerte, en écarts-types. Par défaut : `3,4`. `non` arrête les alertes du canal. |
| `CANAL_LONGUEUR` | `1250` | La longueur du canal en séances. Par défaut : `2500`, comme votre indicateur. |

**Votre liste perso :** ajoutez vos symboles dans `listes/perso.txt`, un par ligne, au format Yahoo Finance : `SHOP.TO` pour la Bourse de Toronto, `QQQ` pour un ETF, `BTC-USD` pour une crypto.

### Limites

- Les cours viennent de **Yahoo Finance**, un service gratuit et non officiel : ils peuvent avoir quelques minutes de retard, et Yahoo peut bloquer un passage. Le suivant réessaie.
- Une alerte arrive jusqu'à 30 minutes après la cassure, parfois plus quand GitHub prend du retard. Pendant la séance, la cassure est mesurée sur le plus haut du jour, et le cours peut redescendre sous le niveau avant la clôture : regardez le graphique avant d'agir.
- La liste du S&P 500 date de décembre 2026. Pour la mettre à jour, remplacez `listes/sp500.csv`.
- Actions canadiennes : prix et N en dollars canadiens. Crypto : vérifiée seulement pendant les heures du scanner, en semaine.
- Le bilan sur un an est fictif : il ne compte ni frais ni glissement, et ne garantit rien pour la suite. Ce scanner ne donne aucun conseil d'investissement.
- Canal de régression : le calcul suit la méthode standard du canal d'écart-type, la même que le canal de régression de TradingView. Il est refait à chaque passage avec la séance en cours, comme sur votre graphique. Selon les données, les valeurs peuvent différer un peu de celles que vous voyez.
- Le scanner télécharge 10 ans de cours à chaque passage : comptez environ une minute par passage.
- Le fichier `etat/tortues.json` garde la liste des signaux et des alertes déjà envoyés. Le scanner le met à jour lui-même.
