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

## Canal de régression

`canal.py` calcule, pour les **503 actions du S&P 500** et votre liste perso, le **canal d'écart-type** de l'indicateur « Std Dev Channel » de leojez sur TradingView, avec vos réglages : longueur 2500, source clôture. Il vous écrit sur Telegram quand une action touche le bas de son canal. Il passe toutes les 30 minutes pendant la séance de New York, du lundi au vendredi, avec les mêmes secrets Telegram que le radar.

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

### Mise en route

1. Les secrets `TELEGRAM_BOT_TOKEN` et `TELEGRAM_CHAT_ID` du radar suffisent : rien à ajouter.
2. **Testez** : onglet Actions, puis **Canal de régression**, puis **Run workflow**, et choisissez `test`. Vous recevez les actions qui sont dans le niveau, avec une alerte en exemple et la façon de la lire.
3. Ensuite, il tourne tout seul et envoie seulement les nouvelles alertes.

**Voir ce que le scanner trouve, sans rien envoyer :** Run workflow, puis `diagnostic`. Le journal du passage affiche les actions dans le niveau, puis les plus basses dans leur canal.

**Mettre en pause :** onglet Actions, puis Canal de régression, puis le menu `···`, puis **Disable workflow**.

### Réglages

Dans Settings, puis Secrets and variables, puis Actions, onglet **Variables**, puis **New repository variable** :

| Variable | Valeur | Effet |
| --- | --- | --- |
| `CANAL_ECARTS` | `2,3` | Les lignes du bas du canal qui déclenchent une alerte, en écarts-types. Par défaut : `3,4`. `non` arrête les alertes. |
| `CANAL_LONGUEUR` | `1250` | La longueur du canal en séances. Par défaut : `2500`, comme votre indicateur. |
| `CANAL_UNIVERS` | `perso` | Ne suit que votre liste perso, sans le S&P 500. |

**Votre liste perso :** ajoutez vos symboles dans `listes/perso.txt`, un par ligne, au format Yahoo Finance : `SHOP.TO` pour la Bourse de Toronto, `QQQ` pour un ETF, `BTC-USD` pour une crypto.

### Limites

- Les cours viennent de **Yahoo Finance**, un service gratuit et non officiel : ils peuvent avoir quelques minutes de retard, et Yahoo peut bloquer un passage. Le suivant réessaie.
- Une alerte arrive jusqu'à 30 minutes après le contact avec la ligne, parfois plus quand GitHub prend du retard. Elle se base sur le plus bas du jour, et le cours peut être remonté entre-temps : regardez le graphique avant d'agir.
- La liste du S&P 500 date de décembre 2026. Pour la mettre à jour, remplacez `listes/sp500.csv`.
- Actions canadiennes : prix en dollars canadiens. Crypto : vérifiée seulement pendant les heures du scanner, en semaine.
- Le calcul suit la méthode standard du canal d'écart-type, la même que le canal de régression de TradingView. Il est refait à chaque passage avec la séance en cours, comme sur votre graphique. Selon les données, les valeurs peuvent différer un peu de celles que vous voyez.
- Le scanner télécharge 10 ans de cours à chaque passage : comptez environ une minute par passage.
- Le fichier `etat/canal.json` garde la liste des alertes déjà envoyées. Le scanner le met à jour lui-même.
- Ce scanner ne donne aucun conseil d'investissement.

## Copieur de meme coins (argent fictif)

`copieur.py` cherche des traders de meme coins sur Solana, vérifie s'il rapporterait de les **copier**, puis copie en direct ceux qui passent ce test. Tout se fait **en argent fictif**, au prix réel du moment : il n'envoie aucune transaction et ne demande **aucune clé privée**. Ne donnez jamais la vôtre.

### Résultat des essais (25 décembre 2026)

**Copier les bons traders fait perdre de l'argent.** Leurs vrais trades ont été rejoués au prix de chaque seconde, frais compris :

| Méthode | Trades | Résultat moyen par trade |
| --- | --- | --- |
| 26 traders connus : ce qu'ils gagnent, eux | 446 | **+31 %** |
| Les copier 4 secondes après (le délai du bot) | 187 | **-10 %** |
| Les copier 1 seconde après | 184 | -4 % |
| Acheter quand au moins deux d'entre eux ont pris le même token | 48 | -14 % |

- **Pourquoi** : d'autres robots achètent dans les mêmes secondes. On achète plus cher que le trader et on revend moins cher que lui. Même sans aucun frais, la copie à 4 secondes perd 7 %. Dans plus de la moitié des cas, le prix a déjà trop monté et le bot refuse d'acheter.
- **Les traders plus lents** ne font pas mieux. Copier tous les ordres de 20 d'entre eux aurait rapporté 6 % par token sur les 30 jours qui les ont fait entrer au classement, mais perdu 8 % juste avant : leur bon mois tenait surtout à la chance.
- **Un seul trader** restait rentable à copier. Mais ses 24 derniers gros tokens sont tous tombés à zéro, le plus souvent moins de cinq minutes après sa vente. Au moindre retard, on perd tout : le bot écarte ce genre de trader.
- **La sélection du bot**, lancée ce jour-là sur 78 traders, n'en a retenu **aucun**. Elle part des plus gros gains (plus de 20 000 $ en 30 jours) et des traders connus : elle ne voit pas les autres.
- **Des traders moins connus** : environ 6 000 wallets ont gagné au moins 15 % en 30 jours avec assez de trades, dont environ 700 au rythme humain. Sur 58 de ces derniers tirés au hasard, la moyenne ne gagnait **rien** avant ce bon mois. Six étaient bons avant et pendant. Copiés 4 secondes après, sans la limite de hausse, trois des cinq meilleurs font perdre et deux restent possibles : +5 % sur 54 trades (entre -8 % et +19 %) et +9 % sur 14 trades (entre -23 % et +55 %). Rien n'est donc **prouvé**, et ils achètent de tout petits tokens que le bot refuse.

### Fonctionnement

- **Choix des traders**, tous les dix jours : les traders connus qui gagnent et ceux du classement au rythme humain. Le bot rejoue 8 de leurs trades avec son retard, ses frais et ses règles, puis 24 autres si ce premier essai est gagnant. Il ne garde que ceux dont la copie aurait nettement rapporté, et aucun de ceux dont les tokens tombent à zéro. **Si personne ne passe, il n'achète rien.** Un trader est aussi écarté si 10 copies n'ont rien rapporté.
- **Avant chaque achat** : au moins 30 000 $ de liquidité, création de tokens et gel désactivés, pas de signalement suspect, pas trop de tokens chez le créateur ou chez quelques gros wallets, revente possible, et un prix qui n'a pas déjà pris plus de 15 %.
- **Vente** : quand le trader vend, à -30 %, la moitié à +100 %, ou après 24 heures. Les prix sont vérifiés toutes les 10 à 30 secondes : une chute brutale peut coûter bien plus que 30 %.
- **Bilan** sur Telegram chaque jour, avec le résultat de chaque trader copié. Les frais et un prix d'exécution moins bon sont comptés.

### Mise en route sur un petit serveur

Vu les essais ci-dessus, **le copieur n'achètera sans doute rien** : il vérifie les traders tous les dix jours et vous prévient si l'un d'eux devient copiable. Le serveur coûte quelques dollars par mois : ne le louez que si cette surveillance vous intéresse.

Tout se fait depuis un téléphone, sans terminal :

1. Préparez trois valeurs : le **token** de votre bot et votre **Id** Telegram (les mêmes que pour le radar, voir plus haut), et une **clé gratuite** de [solanatracker.io](https://www.solanatracker.io/data-api).
2. Dans une note, collez ce texte et remplacez les trois valeurs après les `=` :

```
#!/bin/bash
curl -fsSL --retry 10 --retry-all-errors https://raw.githubusercontent.com/Ang3lzzz21/radar-news-mgc/main/serveur.sh > /root/serveur.sh
bash /root/serveur.sh <<FIN
TELEGRAM_BOT_TOKEN = collez ici
TELEGRAM_CHAT_ID = collez ici
SOLANATRACKER_API_KEY = collez ici
FIN
```

3. Chez [DigitalOcean](https://www.digitalocean.com/pricing/droplets), créez un **Droplet** : **Ubuntu 24.04**, la taille la moins chère, connexion par mot de passe. Dans **Additional Options**, activez **Startup scripts** et collez-y votre texte. Validez.
4. En quelques minutes, vous recevez sur Telegram une vérification, puis « Copieur en marche ». Rien au bout de dix minutes ? Le token ou l'Id est faux : supprimez le serveur et recommencez.

Le serveur redémarre le bot tout seul après une panne, et prend chaque jour la dernière version de ce dépôt. **Pour ne plus payer, supprimez le Droplet** (Destroy) : l'éteindre ne suffit pas. Évitez Hetzner, qui a [déclaré interdire](https://www.theblock.co/post/165976/host-of-10-of-ethereum-nodes-prohibits-crypto-usage-discussing-consequences) les programmes liés aux cryptos.

Dans la console du serveur, `sudo copieur` montre les commandes : bilan, journal, arrêt, changement de clés. Sur un autre serveur Ubuntu 24.04, téléchargez `serveur.sh` et lancez `sudo bash serveur.sh`.

### Sur un ordinateur

Il faut [Python](https://www.python.org/downloads/) 3.11 ou plus récent, et un ordinateur qui reste allumé. GitHub Actions ne convient pas. Téléchargez ce dépôt (bouton **Code**, puis **Download ZIP**), copiez `copieur.env.exemple` sous le nom `copieur.env` et remplissez-le. Ce fichier contient vos clés : **ne le mettez jamais sur GitHub**. Ensuite, dans le dossier du dépôt (sous Windows, écrivez `py` à la place de `python3`) :

```
python3 -m pip install -r requirements-copieur.txt
python3 copieur.py test      # vérifie chaque service et vous écrit sur Telegram
python3 copieur.py traders   # vérifie les traders (quelques minutes) et montre ceux qui passent
python3 copieur.py           # lance le copieur (Ctrl+C pour l'arrêter)
python3 copieur.py bilan     # montre les gains et les pertes
```

### Bon à savoir

Vérifier les traders demande environ 500 requêtes sur les 2 500 gratuites du mois chez Solana Tracker : évitez de lancer `traders` trop souvent. Pour un seul trader, ajoutez l'adresse de son wallet : `traders ADRESSE` n'en demande qu'une trentaine.

Le serveur Solana public suffit pour essayer, mais il coupe souvent et répond parfois en retard. Pour un usage continu, mettez dans `SOLANA_RPC_URL` l'adresse d'un fournisseur comme [Helius](https://www.helius.dev/pricing), qui a un forfait gratuit.

Pour repartir de zéro, par exemple après avoir changé `COPIEUR_CAPITAL`, arrêtez le copieur et supprimez `etat/copieur.json`.

Un bon résultat fictif ne garantit rien en réel. La plupart des meme coins finissent près de zéro.
