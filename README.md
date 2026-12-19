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
