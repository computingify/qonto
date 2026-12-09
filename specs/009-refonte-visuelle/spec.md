# Spec 009 — Refonte visuelle de QontoUpdate et mode « Justificatifs seulement »

Statut : **arbitrages tranchés le 09/12/2026** (R1→R5 comme proposés, R6
modifié), plus trois ajouts demandés par Adrien (F3, F4, mois en cours en V2).
Résumé de décision interactif : `resume.html`, à côté.

Cadrage confirmé le 09/12/2026 :
- Free, Bouygues et Zoomalia sont **retirés de l'affichage seulement** : leurs
  étapes continuent de tourner et de joindre les factures.
- Le nouveau mode télécharge les factures sur les sites scrapés et les joint
  sur Qonto. Il ne télécharge pas les relevés et ne produit pas de zip.

## Constat

- L'interface (`templates/index.html`) est une colonne de 500 px. Elle est
  sombre et néon, avec des titres en dégradé, des majuscules espacées et des
  halos lumineux. Le journal brut occupe la moitié de l'écran.
- La liste qui se remplit pendant le traitement (`#amzLines`) est une suite de
  phrases du genre « Zoomalia · Solio : 2 jointe(s) · 0 sans justificatif ». Une
  ligne par source et par société, sans hiérarchie, avec des « (s) ». Avec
  quatre sources et trois sociétés, on peut avoir jusqu'à douze lignes
  indistinctes.
- L'état d'une société s'affiche dans trois endroits séparés : la pastille, la
  liste des sources et l'encadré « Problèmes détectés ». Il faut les recouper
  soi-même.
- Il n'y a qu'un bouton, « Démarrer », pour la génération complète : relevés,
  Bourse Direct, justificatifs et zip. Pour joindre seulement une facture
  oubliée, il faut tout relancer.
- La page charge une police depuis Google Fonts. Sans réseau, l'affichage
  change.

## Ce qu'on propose

### V1 — Une fenêtre d'application, direction Apple

- Le même écran unique, dans une fenêtre de 880 px maximum. L'en-tête est
  translucide et collant. Le reste est en listes groupées à la manière de
  macOS ou iOS.
- La police est celle du système (`-apple-system` / SF Pro), sans aucune
  ressource distante. Les couleurs sont les couleurs système (bleu d'accent,
  vert, orange, rouge). Les chiffres sont tabulaires.
- Plus de majuscules espacées, de dégradés ni de halos. Les icônes sont des SVG
  dessinés au même trait, sans emoji ni ▶ ⏹.
- Les mouvements sont courts et interruptibles : apparition de la feuille de
  décision, dépliage d'une société, passage du sablier à la coche. Ils sont
  remplacés par un fondu si `prefers-reduced-motion` est actif.
- Apparence : voir **R1**.

### V2 — Lancer : le mois en titre, deux actions explicites

- Le mois est le **titre de la fenêtre** (« Novembre 2026 »). On le change avec
  les flèches ‹ › ou en cliquant sur le titre, qui ouvre la liste des treize
  derniers mois.
- **Mois en cours** : aucun message d'erreur. Une pastille « en cours »
  s'affiche à côté du titre et la ligne « Générer le mois » est **masquée**.
  Seule « Joindre les justificatifs » reste proposée (R3). Le serveur continue
  de refuser `full` sur le mois en cours.
- Deux actions sont posées côte à côte, chacune avec une phrase qui dit ce
  qu'elle fait :
  - **Générer le mois** (action principale) : relevés Qonto et Bourse Direct,
    justificatifs, puis zip copié dans le dossier de chaque société. C'est le
    traitement actuel, inchangé.
  - **Joindre les justificatifs** (action secondaire) : factures Amazon,
    Bouygues, Free et Zoomalia récupérées sur les sites, plus Google et CDVI
    depuis les mails, puis jointes sur Qonto. Pas de relevé, pas de Bourse
    Direct, pas de zip.
- Pendant le traitement, les deux actions laissent la place à une barre de
  progression : nom de l'action, société en cours (« 2 sur 3 ») et bouton
  **Arrêter**.
- À la fin, un bandeau de résultat apparaît (« Novembre 2026 généré : 2 sociétés
  sans problème, 1 à vérifier »). Les deux actions réapparaissent juste en
  dessous pour relancer : pas de bouton « Relancer » en plus (comme dans la
  maquette validée).

### V3 — La liste des sociétés remplace pastilles, lignes et encadré

Une liste groupée, avec une ligne par société (ADN-Dev, ADN-Group, Solio).
Chaque ligne porte :

- un monogramme de couleur propre à la société ;
- le nom et une sous-ligne d'état : « En attente », « En cours… »,
  « Terminé », « 2 points à vérifier », « Échec : relevé Qonto non récupéré » ;
- à droite, une icône d'état (cercle vide, sablier animé, coche verte,
  triangle orange ou croix rouge) ;
- **la ligne Amazon** sous forme de compteurs lisibles : « 3 jointes »,
  « 1 sans justificatif », « 2 en attente de décision ». Le pluriel est
  correct, sans « (s) ».

Free, Bouygues et Zoomalia **n'ont plus de ligne**. Leurs problèmes sont
traités selon **R5**.

Une ligne orange ou rouge **se déplie** au clic et montre les messages de la
société : cause exacte, nom du fichier attendu, liens. L'encadré séparé
« Problèmes détectés » disparaît. Les problèmes généraux (`_global_`, mois
invalide…) s'affichent dans un bandeau au-dessus de la liste.

### V3 bis — Choix des sociétés (R6)

Chaque ligne de société porte une case à cocher, visible quand rien ne tourne.
Les trois sont **cochées par défaut** à chaque ouverture de l'app. Si aucune
n'est cochée, les deux actions sont désactivées et un message le dit. Les
sociétés décochées affichent « Non sélectionnée ». `/api/start` reçoit
`societies: [...]`, et le script reçoit `--societies adn-dev,solio`. Une société
inconnue est refusée (400).

### V4 — « Justificatifs manquants » : même contenu, nouvelle mise en forme

Le fond de la carte des specs 001 à 003 ne change pas : mêmes transactions,
mêmes choix (joindre la facture trouvée, joindre un fichier, réessayer),
glisser-déposer, mêmes refus, « Continuer sans eux » et « Arrêter ici ».

- Chaque transaction est une rangée. À gauche, la source et la référence. À
  droite, le montant en gros. Dessous, la cause en clair, les liens, puis les
  actions sous forme de boutons à bascule.
- Un état est affiché à droite : *manquante*, *justifiée* ou *à rechercher*.
- La zone de dépôt est en pointillés dans la rangée. Au survol d'un fichier,
  elle s'allume. Un fichier refusé s'affiche en rouge avec sa raison.
- Le pied de la carte reste visible au défilement. Il contient le résumé (« Il
  manquera 1 justificatif : Amazon 49,90 € du 12/11 ») et les deux boutons.
- La carte est une **feuille au premier plan**, avec le fond assombri (R2).

### F3 — Fermer la feuille et la rouvrir pendant le traitement

- La feuille a une croix de fermeture, et Échap la ferme aussi. Fermer ne
  répond pas : le script reste en attente, comme aujourd'hui tant qu'on n'a pas
  validé.
- La feuille fermée, la barre de progression affiche « en attente de ta
  décision » et un bouton **Ouvrir la décision**. La ligne de la société
  affiche « clique pour ouvrir la décision », et un clic la rouvre.
- Les choix déjà faits et les fichiers déjà déposés sont conservés entre la
  fermeture et la réouverture.

### F4 — Joindre après coup, une fois le traitement terminé

- À la fin de chaque société, le script envoie la liste de ses transactions
  laissées sans justificatif (`@@LEFT|{society, period, items}`). Chaque item a
  le même format qu'un item de décision, plus l'id de la transaction Qonto. Ce
  sont les `left_ids` des sources et les transactions laissées par « Arrêter
  ici » ou par un arrêt. Le lanceur garde cette liste jusqu'au lancement
  suivant.
- Un clic sur une société qui a des manquants (« clique pour joindre N
  justificatifs ») rouvre la feuille en mode **après coup** : sur chaque
  transaction, seulement « Joindre un fichier » (bouton ou glisser-déposer,
  mêmes contrôles que la spec 003), puis **Joindre sur Qonto** et **Fermer**.
- Les fichiers passent par `/api/decision/file` (dossier temporaire), puis
  `POST /api/attach {society, items: {<transaction>: [fileId]}}`. Le lanceur
  lance `getTransactionAttachments.py --attach <société>` avec un fichier JSON
  des chemins, qui appelle `Qonto.addAttachment` pour chacun. Ce qui est joint
  disparaît de la liste des manquants, les compteurs et le niveau de la
  société sont mis à jour, et le journal le note. En cas d'échec, le message
  s'affiche dans la feuille et rien n'est retiré.
- Après une génération complète, la feuille le précise : « Le zip de ce mois
  est déjà fait : régénère le mois pour y faire entrer ces fichiers. » On ne
  refait pas le zip automatiquement.

### V5 — Journal replié

Le journal brut reste disponible, sous une ligne « Journal » repliée par
défaut (**R4**). Il est en police à chasse fixe, sur un fond neutre, avec les
erreurs en rouge. Il défile seul tant qu'on est en bas.

### F1 — Mode « Joindre les justificatifs »

- Le lanceur accepte `mode: "full" | "attachments"`, et le script accepte
  `--attachments-only`.
- En mode `attachments`, pour chaque société : `addMissingAttachment()`
  (Google, CDVI) puis `addSourceAttachments()` (Amazon, Bouygues, Free,
  Zoomalia, avec la carte « Justificatifs manquants »). On n'exécute **ni**
  `boursedirect.download_statements`, **ni** `downloadStatement`, **ni**
  `receiveTransactionAttachment`, **ni** le zip et sa copie.
- Les états sont les mêmes. Une société est verte si tout est joint, orange si
  des transactions restent sans justificatif, rouge en cas d'échec technique.
  « Arrêter ici » arrête le traitement comme aujourd'hui, mais aucun zip n'est
  à supprimer.
- Mois en cours : selon **R3**.

### F2 — Compteurs structurés

`decision.summary()` envoie en plus du texte les compteurs `joined`, `partial`,
`left` et `pending`. L'interface les affiche sous forme de compteurs, et le
texte reste le repli pour l'ancien format. Le filtrage Free, Bouygues et
Zoomalia se fait dans l'interface : le script et les tests 002 et 006 ne
changent pas.

### DESIGN.md

Il est créé à la racine du dépôt **à la fin de l'implémentation**, d'après
l'écran construit et non d'après des intentions. Il contient les tokens
(couleurs claires et sombres, espacements, rayons, typographie), les composants
(liste groupée, ligne de société, compteur, bouton principal et secondaire,
bouton à bascule, zone de dépôt, feuille), les règles de mouvement et une
section « Before the PR ». `PRODUCT.md` (contexte produit) est créé en même
temps.

## Ce qu'on ne fait pas

- Aucun changement de fond sur le traitement complet : relevés, Bourse
  Direct, scraping, règles de rapprochement, zip, noms de fichiers.
- Free, Bouygues et Zoomalia ne sont pas désactivés, et leur code n'est pas
  supprimé.
- On ne passe pas à un framework. L'interface reste en HTML, CSS et JS natifs
  dans `templates/index.html`. Le CSS peut aller dans `static/app.css` si le
  fichier devient trop long.
- Pas de nouvelle page, pas de réglages dans l'interface, pas d'historique des
  mois générés.
- L'API Flask (`/api/logs`, `/api/decision`…) garde ses contrats. Seuls
  s'ajoutent `mode` et `societies` dans `/api/start`, `left` dans
  `/api/logs`, et `POST /api/attach` (F4).
- Pas de zip refait automatiquement après une jointure après coup.

## Risque

- La refonte réécrit tout le JS de l'interface : pour la carte de décision, il
  y a un risque de régression sur les dépôts de fichiers, les retraits,
  l'attente des envois avant « Continuer » et l'état `inert`. La logique
  actuelle est reprise telle quelle (mêmes fonctions et mêmes appels à l'API),
  seul le rendu change. Les tests 003 côté lanceur restent verts, et un essai
  réel est fait sur un mois déjà clos en mode « Joindre les justificatifs ».
- En mode « Joindre les justificatifs », une facture jointe ne finit dans le
  zip qu'à la prochaine génération du mois. C'est voulu, et la phrase sous le
  bouton le dit.

## Arbitrages (tranchés le 09/12/2026)

| # | Question | Décision |
| --- | --- | --- |
| R1 | Apparence | Suivre le réglage du Mac (clair ou sombre) |
| R2 | Carte « Justificatifs manquants » | Feuille au premier plan, avec le fond assombri, qu'on peut fermer et rouvrir (F3) |
| R3 | « Joindre les justificatifs » sur le mois en cours | Autorisé. « Générer le mois » est masquée, sans message |
| R4 | Journal | Replié par défaut |
| R5 | Problèmes Free, Bouygues et Zoomalia | Toujours visibles dans le détail de la société |
| R6 | Sociétés traitées | **Au choix**, par des cases, toutes cochées par défaut |

## Tests

- `test_009_*` : `--attachments-only` n'appelle ni Bourse Direct, ni
  `downloadStatement`, ni `receiveTransactionAttachment`, ni le zip. Il appelle
  `addMissingAttachment` et `addSourceAttachments` pour chaque société.
  `StopRequested` arrête toujours les sociétés suivantes.
- `/api/start` : `mode` inconnu refusé (400). Mois en cours refusé en `full`,
  et en `attachments` selon R3.
- `decision.summary` : les compteurs sont présents et le texte est inchangé.
- `--societies` : seules les sociétés demandées sont traitées, et une société
  inconnue est refusée.
- `@@LEFT` : il est émis avec les transactions laissées, y compris après
  « Arrêter ici ».
- `/api/attach` : refusé pendant un traitement, refusé pour une transaction
  absente des manquants ou pour un fichier inconnu. En cas de succès, la
  transaction est retirée des manquants. `--attach` appelle `addAttachment`
  pour chaque chemin, et un échec Qonto est remonté.
- La suite existante (001 à 008) reste verte.
- Contrôle visuel (Playwright), en clair et en sombre, à 1280 et 760 px :
  attente, en cours, carte de décision avec un refus, fin avec orange et rouge
  dépliés, noms longs, 0 et 12 transactions dans la carte.
