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

## Copieur de meme coins

`copieur.py` suit des traders de l'application **fomo** et copie leurs achats et leurs ventes de meme coins, au prix réel du moment. Il commence **en argent fictif** : le vrai argent reste éteint tant que vous ne l'allumez pas. Il ne demande **jamais** la clé privée d'un wallet : ne donnez jamais la vôtre.

### Deux façons de le faire tourner

| | Rapide : petit serveur | Gratuit : GitHub Actions |
|---|---|---|
| Copie le trader après | 1 à 3 secondes | environ 25 minutes |
| Prix | [4 $ par mois](https://www.digitalocean.com/pricing/droplets), ou 0 $ sur un ordinateur qui reste allumé | 0 $ |
| Traders copiés au départ | dix, tous à l'essai | miloshquant |
| Achats au départ | environ 5 par jour | environ 1 par semaine |
| Cherche d'autres traders tout seul | oui, jour et nuit | non |
| Vrai argent | possible sur le petit serveur, quand un trader a réussi son essai | non |

Choisissez l'une ou l'autre : avec les deux, vous recevrez chaque message en double.

### Qui il suit

Plus de 34 000 wallets ont été passés au crible, et les trades de 25 000 d'entre eux relus, au moins en partie. **Aucun n'a encore fait ses preuves.** Le copieur suit les plus prometteurs, dix au plus, tous en argent fictif pour commencer. Les places libres vont à ceux qu'il trouve lui-même, sauf si une vérification plus poussée les a recalés depuis. Voici ce que leur copie aurait rapporté avec les règles du bot, 3 % de frais par ordre (un peu plus que les frais mesurés) et le vrai prix relevé sur la blockchain cinq secondes après chacun de leurs trades. Chaque gain y est limité à +200 %, puisque le bot vend à trois fois la mise :

| À l'essai | Copies | Gain moyen par copie | Copies gagnantes | Chances d'être vraiment bon |
|---|---|---|---|---|
| xGCX…Xmkg, avec ses anciens wallets | 141 | +23 % (entre +14 % et +32 %) | 65 % | 95 % |
| AKzv…jgjZ | 53 | +28 % (entre +9 % et +47 %) | 64 % | 15 % |
| 6K9g…EUDu | 22 | +30 % (entre +9 % et +51 %) | 73 % | 7 % |
| miloshquant | 49 | +24 % (entre +5 % et +43 %) | 49 % | 7 % |
| Dgv3…tJKT | 49 | +19 % (entre +3 % et +35 %) | 59 % | 6 % |
| ALxK…yK19 | 143 | +6 % (entre −1 % et +13 %) | 47 % | 3 % |
| 2CaG…76gF, avec son ancien wallet | 45 | +16 % (entre −2 % et +34 %) | 42 % | 2 % |
| J7nr…hNPZ | 84 | +10 % (entre −3 % et +23 %) | 32 % | 1 % |
| 4CdL…jLF7 | 14 | +64 % (entre +9 % et +119 %) | 50 % | 1 % |
| L'équipe du lundi et du jeudi (voir plus bas) | 12 | +28 % (entre +8 % et +48 %) | 75 % | 25 % |

**Ne regardez que la dernière colonne.** En choisissant les meilleurs parmi des milliers, on choisit surtout les plus chanceux : leurs gains passés sont trop beaux. « Vraiment bon » veut dire qu'on gagnerait au moins 2 % par copie en le copiant longtemps. C'est très rare : copier un gros trader de fomo pris au hasard fait perdre 20 % par copie en moyenne (6 200 traders et 330 000 copies relus), et le bot suppose qu'un sur deux mille est vraiment bon (un sur cent pour les équipes dont on achète les lancements : on en a étudié une dizaine, pas des milliers). Chaque copie connue fait ensuite monter ou descendre ses chances à lui, sans jamais dépasser 95 % : même le meilleur passé ne dit pas si un trader va changer.

Rien ne prouve donc pour l'instant qu'on gagne de l'argent en les copiant. Un trader réussit son essai quand, après au moins 10 copies fictives, il gagne et a au moins deux chances sur trois d'être vraiment bon.

Attention à xGCX…Xmkg, AKzv…jgjZ, 6K9g…EUDu et Dgv3…tJKT : ils achètent presque toujours les mêmes coins, qui viennent sans doute d'une même équipe. Elle en lance plusieurs par semaine, en prend elle-même la moitié dès la naissance, puis revend sa part petit à petit pendant que le prix monte. Ces coins finissent presque tous à zéro, et un sur quatre s'effondre dès les premières heures. Ces quatre traders sont donc un seul pari, pas quatre : ils gagnent, perdent ou s'arrêtent ensemble. Pour eux, et pour les wallets trouvés autour d'eux, le copieur accepte que quelques wallets, ou le créateur du coin, détiennent autant de tokens, mais il ne leur laisse pas plus de cinq places sur dix.

Il ne les copie que si le coin est encore petit : 200 SOL de valeur totale au plus, soit environ 12 000 $. Plus on achète ces coins bas, plus on gagne : sur dix wallets qui y jouent, les copies ont rapporté 57 % en moyenne sous 130 SOL, 14 % entre 130 et 200 SOL, et fait perdre 10 % au-dessus. Leurs notes, dans le tableau, tiennent compte de cette limite.

Il les achète en deux fois. Tant que l'équipe garde beaucoup de tokens, elle peut tout vendre d'un coup : c'est le plus souvent là que le prix s'effondre. Le bot met donc peu d'argent avec le trader, la moitié d'un achat normal, puis trois fois plus quand l'équipe garde moins de 10 % du coin. Il renonce à ce deuxième achat si le coin est en train de tomber (30 % sous son plus haut), et attend s'il vaut déjà 200 SOL. Sur les 96 coins achetés par la personne derrière xGCX…Xmkg depuis la mi-août 2026, il l'aurait fait 67 fois, avec 37 % de gain en moyenne et 87 % de gagnants. Cinq fois, il aurait quand même perdu plus de la moitié de cette mise. À baisses égales, l'argent aurait fini environ deux fois plus haut qu'avec un seul achat. Pour reconnaître l'équipe, le bot cherche qui a pris au moins 5 % du coin dans les deux secondes après sa naissance ; s'il ne trouve personne, il n'y a pas de deuxième achat.

Il les revend dès que le coin vaut 280 SOL, soit environ 17 000 $, même si le trader garde les siens. En décembre 2026, dix de ces coins sur dix-sept ont plafonné entre 300 et 351 SOL, et deux seulement sont montés plus haut : attendre rapporte peu, et ils peuvent s'effondrer à tout moment. Sur 374 copies relues, vendre là aurait rapporté 3 % de plus par copie en moyenne.

Derrière xGCX…Xmkg, il y a une seule personne et une cinquantaine de wallets au moins, qui envoient tous leur argent aux trois mêmes comptes d'échange. Elle a acheté presque tous les coins de cette équipe depuis juillet 2026, le plus souvent dans la minute qui suit leur naissance, et un des wallets de l'équipe lui a envoyé 73 SOL : elle en fait sans doute partie. Son passé est donc bien plus long que celui de ce wallet, ouvert en novembre : la copier aurait rapporté chaque mois depuis juillet. Rien ne dit que cette équipe continuera pareil.

Elle achète chaque coin avec plusieurs wallets à la suite, à une dizaine de secondes d'écart. Le bot suit donc la personne, pas un seul wallet : il connaît les cinq dont elle se sert en décembre 2026, copie le premier qui achète, et ne fait qu'un essai pour tous. À la vente, il fait comme celui qui garde le plus longtemps, sans compter ceux qui ont acheté plus de 30 secondes après le premier, car ils revendent souvent trop tard. Sur 122 coins, cela aurait rapporté 7 % de plus par coin (à 5 % près) que vendre avec le premier. Et comme elle remplace ses wallets tous les un à trois mois, le bot cherche chaque jour les nouveaux (point 4, plus bas).

D'août à décembre, elle a aussi acheté 72 de ces coins avec trois comptes fomo, le plus souvent une demi-minute après son wallet principal. Ces vrais achats permettent de vérifier les calculs. Une demi-minute plus tard, le prix avait à peine changé : +1 % en moyenne. Ils ont rapporté 12 % par coin en moyenne, frais compris, alors qu'une copie calculée sur les mêmes coins en aurait rapporté environ 35 : elle a souvent revendu ces comptes-là bien après son wallet principal, parfois une fois le prix effondré. Vendre en même temps qu'elle, à quelques secondes près, est donc ce qui compte le plus.

**L'équipe du lundi et du jeudi** n'est pas un trader. C'est une autre équipe, qui lance un coin presque chaque lundi et chaque jeudi, entre 13 h 30 et 15 h UTC, toujours de la même façon. Il n'y a donc personne à copier : le bot repère lui-même la naissance du coin. L'équipe le crée avec un outil public, Uxento, et laisse 0,05 SOL de pourboire pour passer devant tout le monde, alors que presque tous les autres en laissent 0,003. Certains jours, elle fait un ou plusieurs essais avant le bon : le prix monte à six ou dix fois celui de la naissance, puis tombe à zéro d'un seul coup. Les treize essais relus étaient tous morts en dix minutes.

Le bot attend donc douze minutes. Si le coin tient encore, il l'achète dès qu'il vaut moins de neuf fois son prix de naissance, jusqu'à une heure et demie après cette naissance. Il le revend quand il vaut treize fois ce prix (364 SOL, soit environ 22 000 $), juste avant le passage sur le grand marché, parce que ces coins s'y effondrent souvent. Il le revend aussi si l'équipe l'abandonne (moins de trois fois le prix de naissance), s'il passe sur le grand marché d'un seul coup, ou au bout de 18 heures. Du 19 octobre au 28 décembre 2026, le bot aurait reconnu 18 lancements encore debout après douze minutes (un dix-neuvième, créé avec un autre outil, lui aurait échappé), et 16 sont arrivés sur le grand marché. Il en aurait acheté 12 et gagné 9 fois, avec 28 % de gain en moyenne, frais compris ; la pire perte est de 77 %. Ces règles ont été choisies en regardant ces lancements-là : la suite sera sans doute un peu moins bonne. Et si l'équipe change d'outil ou de pourboire, le bot ne verra plus ses coins.

Chaque trader a son propre essai : si deux d'entre eux achètent le même coin, le bot en fait deux copies fictives, et chacune est vendue quand le sien vend. Avec du vrai argent, il n'achète jamais deux fois le même coin en même temps.

- **Les petits coins seulement.** Sur 9 400 achats de 97 gagnants de fomo, copier leurs coins de moins de 30 000 $ aurait rapporté 5 % en moyenne, et copier ceux de plus de 100 000 $ aurait fait perdre 17 %. Même chez les meilleurs, les gros coins n'ont rien rapporté : le copieur n'en achète pas.
- **La vitesse compte.** Les bons traders sont suivis par d'autres bots : le prix monte juste après leurs achats. Cinq secondes après GerardGamba ou bigwarzeth, il a déjà pris de 20 à 90 %. Le copieur refuse un achat si le prix a pris plus de 15 %.
- **Un bon trader ne le reste pas toujours.** 0xx_Hammy a été copié au tout début, puis retiré le 26 décembre 2026 : depuis la fin septembre, le prix prend environ 30 % dans les cinq secondes après lui, et la plupart des copies perdraient.
- **Le gain vient de quelques gros coups**, et environ la moitié des copies perdent. L'argent fictif sert à vérifier sur leurs **nouveaux** trades, sans rien risquer.
- **Rappel** : neuf wallets fomo sur dix [perdent de l'argent](https://bitquery.io/investigations/fomo-app-traders-lose-money), frais compris.

### Il en cherche d'autres tout seul

Sur le petit serveur ou un ordinateur, jour et nuit, sans clé ni abonnement : tous les trades de fomo sont publics, inscrits sur la blockchain Solana.

1. Il étudie un trader après l'autre :
   - une fois sur deux, un wallet qui achète souvent les mêmes coins que les traders suivis, au même moment : à chaque achat d'un trader suivi, il relève qui a acheté ce coin juste avant et juste après lui, et retient les wallets vus sur trois coins. Il saute ceux qui achètent aux mêmes secondes qu'un trader déjà connu : c'est sans doute la même personne. Trois des traders du tableau ont été trouvés ainsi ;
   - sinon, d'abord ceux de `listes/candidats.txt`, les plus prometteurs, puis des wallets tirés au hasard parmi ceux qui viennent de faire un trade d'au moins 100 $, avec au moins 1 000 $ sur leur compte. Il saute ceux qui ont déjà été étudiés sans succès (`listes/deja_lus.txt`).
2. Il refait les copies de ses anciens coins, sauf ceux que le bot aurait refusés (trop gros, trop petits, montés trop vite), et sauf le coin gagnant qui l'a fait remarquer : parmi des milliers d'acheteurs, beaucoup ont juste eu de la chance. Il s'arrête dès que ses chances d'être vraiment bon deviennent trop faibles : cinq à dix coins suffisent presque toujours, et moins encore s'il achète plusieurs coins par jour, car les bons en achètent rarement plus d'un. Pour les autres, il relève les vrais prix cinq secondes après leurs derniers trades, puis remonte plus loin dans leur passé : un trader peut sembler excellent depuis trois semaines, et n'avoir rien gagné avant. Il garde ceux qui ont encore au moins 1 % de chances. C'est peu, mais vingt fois plus qu'un inconnu. S'il en manque un peu, il revoit le trader dix jours plus tard.
3. Il l'essaie ensuite **en argent fictif**. Dix traders sont suivis au plus : ceux qui ont le plus de chances d'être vraiment bons. Un trader qui réussit son essai peut être copié avec du vrai argent : c'est bon signe, pas une garantie. Il laisse sa place si un autre a nettement plus de chances que lui, si les siennes ont presque disparu après 15 copies, ou s'il ne trade plus depuis deux semaines.
4. Chaque jour, il cherche si un trader suivi se sert d'un nouveau wallet, et quatre fois par jour s'il se tait depuis deux jours : tous ses wallets finissent par envoyer leur argent aux mêmes comptes d'échange. Un nouveau wallet doit avoir acheté au moins deux coins depuis son premier envoi, et les mêmes que les traders suivis si l'ancien trade encore. Le bot le copie alors en plus des autres, sauf si ses propres copies auraient perdu de l'argent, et l'essai continue sans repartir de zéro. C'est possible pour les traders dont ces comptes sont connus, inscrits dans `listes/traders.json` : xGCX…Xmkg et 6K9g…EUDu. S'ils en changent un jour, le bot s'en aperçoit dès que deux de leurs wallets envoient de l'argent au même nouveau compte.

Les vraiment bons sont très rares : il peut se passer des semaines entre deux trouvailles. `/traders`, sur Telegram, montre où il en est.

### Il note aussi tout le marché

Sur le petit serveur, un deuxième programme, `carnet.py`, lit jour et nuit tous les échanges des coins nés sur pump.fun, grâce au service public et gratuit de [SQD](https://sqd.dev). Pour chaque wallet, il note ce que le bot aurait gagné ou perdu en copiant ses achats.

1. Toutes les dix minutes environ, il refait la liste des traders dont la dernière semaine, sur dix coins au moins, est presque impossible à expliquer par la chance.
2. Les meilleurs changent souvent de wallet. Pour les reconnaître, on cherche qui a payé chaque wallet : deux wallets payés par le même compte sont à la même personne, sauf si c'est le compte d'une plateforme. Beaucoup sont remplis juste avant de servir : le même service gratuit donne alors la réponse pour tous d'un seul coup. Pour les autres wallets actifs, le bot (`preuves.py`) le demande à Solana, un par un. On cherche aussi pour les wallets qui perdent : sinon, une équipe qui a mille wallets n'en montrerait que les gagnants. Un trader dont on connaît plusieurs wallets est accepté un peu plus facilement qu'un wallet isolé : la chance y joue moins. Et certaines équipes vident chaque wallet dans le suivant, parfois plusieurs fois par heure : le bot suit cet argent de compte en compte, jusqu'au wallet qui sert en ce moment.
3. Le bot copie aussitôt leurs nouveaux achats, mais seulement ceux d'un **wallet tout neuf** (moins de huit jours). Il arrête d'en copier un dès que ses wallets lui ont fait perdre quatre mises. Les règles de vente sont les mêmes, avec **10 SOL fictifs à part**.
4. Le bilan (🧪) montre ce que ces copies ont donné.
5. **Avec du vrai argent**, il faut d'abord que trente de ces copies fictives au moins, sur trois jours différents, aient rapporté 5 % en moyenne, frais compris. Le bot vous l'écrit ce jour-là. Si vous avez mis de l'argent et répondu OUI (voir plus bas), chaque copie fictive devient alors aussi un vrai achat, et c'est elle qui dit quand revendre. Il y en a beaucoup, donc un seul message par copie, sans sonnerie. Si elles ne gagnent plus, ou si trente vraies copies ont perdu, il revient tout seul à l'argent fictif.

- **Pourquoi seulement les wallets neufs** : sur trente jours relus, copier les vieux wallets de la même liste ne rapportait presque rien. Un vieux wallet qui vient de passer une bonne semaine a surtout eu de la chance ; ceux qui gagnent pour de bon en changent souvent.
- **Pourquoi refaire la liste sans arrêt** : leurs bons jours durent peu. Une liste vieille d'un à trois jours rapporte environ deux fois moins.
- **Ce que ça aurait donné** : sur les 35 jours du 23 novembre au 28 décembre 2026, en ne se servant à chaque instant que de ce que le bot aurait su, 1 746 copies auraient rapporté 16 % en moyenne, avec 25 jours gagnants. Il faut en retirer environ deux points pour les frais du réseau. Une copie sur deux gagne, et une sur six perd plus de la moitié de sa mise. Mais cela dépend des semaines : celle du 3 au 9 décembre fait plus de la moitié du gain, et sans elle la moyenne est de 13 %. Sur sept autres jours, à la mi-novembre, il n'y avait presque personne à suivre, et les 18 copies auraient perdu 9 % en moyenne. C'est un calcul sur le passé ; l'argent fictif dira si cela continue.
- **`listes/carnet.xz`** contient la semaine d'avant, lue dans les archives publiques de Solana, pour que le carnet ne parte pas de zéro.

### Fonctionnement

- **Vitesse** : le bot regarde deux fois par seconde si le compte d'un trader suivi vient de bouger, et voit ses trades une à trois secondes après lui. Solana le prévient aussi lui-même (une alerte rapide, mais en retard quand il est débordé), et le bot relit leurs trades toutes les minutes environ : si un de ces trois chemins tombe en panne, les autres prennent le relais. Et quand Solana refuse de lui montrer la liste des trades d'un trader qui vient de bouger, ou le trade lui-même, le bot le lit dans les derniers blocs de Solana. Chaque message d'achat dit combien de temps après le trader le bot a acheté.
- **Achat** : 0,1 SOL fictif, ou un dixième de votre vrai argent (en deux fois pour les quatre traders ci-dessus), si c'est son premier achat de ce coin (en racheter rapporte moins), s'il y a mis au moins 5 $, s'il garde encore tout, si le prix n'a pas pris plus de 15 % depuis son achat, et si le coin passe les contrôles (100 000 $ de valeur totale au plus, 40 SOL de liquidité, soit environ 2 400 $, création et gel de tokens désactivés, pas trop de tokens chez le créateur ou chez quelques gros wallets, sauf pour les quatre traders ci-dessus, dont les coins doivent valoir 200 SOL au plus, revente possible, et pas « monté trop vite »).
- **Tout petit achat** : quand un trader met moins de 5 $, il ne fait que tester. Le bot ne le copie pas : chez les mêmes traders, ces achats rapportent 9 % de moins par copie que les autres.
- **Coin monté trop vite** : il a quitté sa plateforme de lancement pour le grand marché dans son premier quart d'heure, et on l'achèterait pendant ce quart d'heure. Le bot le refuse, même si le trader l'achète : sur 3 490 copies relues, ceux-là perdent deux fois plus que les autres (-30 % contre -15 %), et deux sur cinq n'ont jamais été revendus.
- **Vente** : quand il vend, et dans la même proportion, même si c'est un ordre automatique qu'il avait laissé à fomo. S'il a plusieurs wallets, le bot fait comme celui qui garde le plus longtemps (voir plus haut). Dès qu'une copie vaut trois fois sa mise, le bot vend tout sans l'attendre : sur 3 521 copies arrivées là, attendre le trader rapportait un tiers de moins en moyenne. Il n'y a pas de stop : la perte maximale est la mise. Un coin gardé plus de 30 jours est vendu.
- **Messages Telegram** : chaque achat, chaque vente avec ce qu'elle a fait gagner ou perdre, et un bilan les jours où il s'est passé quelque chose. Les achats et les ventes fictifs arrivent sans son : le téléphone ne sonne que pour ce qui compte.

### Vrai argent

Tant qu'aucun trader n'a réussi son essai (ni les 🧪, jugés tous ensemble), il n'y a rien à envoyer : `/argent` répond « pas encore », et le bot vous écrit dès que c'est bon. Ensuite, tout se fait en lui écrivant sur Telegram :

1. `/argent` : il crée son propre wallet et vous donne son adresse.
2. Envoyez-y des SOL, sur le réseau Solana : 0,1 au minimum (1 si seuls les 🧪 ont réussi leur essai), et seulement ce que vous acceptez de **perdre en entier**.
3. Il vérifie tout avec un échange d'essai de 0,01 SOL, puis attend votre **OUI**. Sans lui, il n'achète rien.

| Commande | Effet |
|---|---|
| `/bilan` | gains et pertes en SOL et en dollars : en tout, sur 24 heures, 7 et 30 jours, et trader par trader |
| `/traders` | qui il copie, et combien de traders il a étudiés |
| `/stop` | n'achète plus ; il vend encore quand les traders vendent |
| `/vendre` | revend tout de suite les coins achetés en vrai |
| `/retirer` | revend tout et vous renvoie l'argent, après un petit envoi d'essai |

- Chaque achat prend un dixième de l'argent, entre 0,02 et 1 SOL, et suit seulement les traders qui ont réussi leur essai. Pour les quatre traders liés, il se fait en deux fois (voir plus haut) : un vingtième avec le trader, puis trois vingtièmes si l'équipe n'a presque plus rien.
- Pour les 🧪, chaque copie prend 3 % de l'argent, et il n'y en a jamais plus de dix à la fois : ces coins perdent parfois tous ensemble. Une mise fait au moins 0,05 SOL, sinon les frais mangent le gain : il faut donc avoir 1 SOL (environ 60 $) pour que le bot copie aussi ceux-là.
- Si un cinquième de l'argent est perdu dans la journée, il attend le lendemain (minuit UTC). S'il en manque un tiers par rapport à son plus haut, gains encaissés compris, il s'arrête et vous demande : si les traders deviennent mauvais, une partie des gains est sauvée.
- Les ordres passent par [Jupiter](https://developers.jup.ag/docs/swap/order-and-execute), sans abonnement. Chaque résultat est relu sur la blockchain : une panne ne fait ni acheter deux fois, ni oublier un achat.
- **Avant de supprimer le serveur, faites `/retirer`** : la clé du wallet n'existe que là, et sans elle l'argent est perdu. `sudo copieur cle` l'affiche, pour en garder une copie. Si le serveur ne connaît pas encore cette commande (installé avant le 27 décembre 2026), tapez d'abord `sudo install -m 755 /opt/copieur/code/serveur.sh /usr/local/bin/copieur`.
- Qui contrôle votre Telegram, votre serveur ou ce dépôt GitHub contrôle aussi cet argent : activez la validation en deux étapes sur les trois.

### Rapide, sur un petit serveur

Tout se fait depuis un téléphone :

1. Préparez le **token** de votre bot Telegram (dans @BotFather : `/mybots`, votre bot, puis **API Token**) et votre **Id** (écrivez à @userinfobot).
2. Dans une note, collez ce texte et remplacez les deux « collez ici » :

```
#!/bin/bash
curl -fsSL --retry 10 --retry-all-errors https://raw.githubusercontent.com/Ang3lzzz21/radar-news-mgc/main/serveur.sh > /root/serveur.sh
bash /root/serveur.sh <<FIN
TELEGRAM_BOT_TOKEN = collez ici
TELEGRAM_CHAT_ID = collez ici
FIN
```

3. Chez [DigitalOcean](https://www.digitalocean.com/pricing/droplets), créez un **Droplet** : image **Ubuntu 24.04**, taille **Bundled**, **Basic**, **Regular** à 4 $ par mois, connexion par mot de passe (ou par clé SSH, si DigitalOcean l'exige). Un nouveau compte reçoit [5 $ offerts pendant 90 jours](https://docs.digitalocean.com/platform/billing/signup-credit/), mais il faut enregistrer un [moyen de paiement](https://docs.digitalocean.com/platform/billing/pay-bills/). Dans **Additional Options**, activez **Startup scripts** et collez-y votre texte. Validez.
4. En quelques minutes, vous recevez sur Telegram une vérification, puis « Copieur en marche ». Rien au bout de dix minutes ? Le token ou l'Id est faux : supprimez le serveur et recommencez.

Le serveur redémarre le bot après une panne et prend chaque jour la dernière version de ce dépôt. `sudo copieur` montre les commandes. **Pour ne plus payer, supprimez le Droplet** (Destroy), après `/retirer` si vous y avez mis du vrai argent : l'éteindre ne suffit pas.

### Gratuit, sur GitHub Actions

GitHub ne fait en pratique qu'un tour toutes les 45 minutes environ. À chaque tour, le bot lit sur la blockchain ce que le trader a fait depuis le tour précédent.

1. Les secrets `TELEGRAM_BOT_TOKEN` et `TELEGRAM_CHAT_ID` du radar suffisent : rien à ajouter.
2. **Testez** : onglet Actions, puis **Copieur de meme coins**, puis **Run workflow**, et choisissez `test`. Vous devez recevoir une vérification sur Telegram.
3. Ensuite, il tourne tout seul. `bilan`, au même endroit, envoie les gains et les pertes.

**Mettre en pause :** onglet Actions, puis Copieur de meme coins, puis le menu `···`, puis **Disable workflow**.

**Repartir de zéro :** supprimez `etat/copieur.json`.

### Sur un ordinateur

S'il reste allumé, il copie aussi vite que le petit serveur. Il faut [Python](https://www.python.org/downloads/) 3.11 ou plus récent, et rien d'autre. Copiez `copieur.env.exemple` sous le nom `copieur.env` et remplissez-le : il contient vos clés, **ne le mettez jamais sur GitHub**. Puis, dans le dossier du dépôt (sous Windows, écrivez `py` à la place de `python3`) :

```
python3 copieur.py test      # vérifie chaque service et vous écrit sur Telegram
python3 copieur.py passage   # fait un seul tour
python3 copieur.py           # tourne sans arrêt (Ctrl+C pour l'arrêter)
python3 copieur.py traders ADRESSE   # étudie un trader (jusqu'à une demi-heure)
python3 copieur.py bilan     # montre les gains et les pertes
```

Un bon résultat fictif ne garantit rien en réel. La plupart des meme coins finissent près de zéro. Ce bot ne donne aucun conseil d'investissement.
