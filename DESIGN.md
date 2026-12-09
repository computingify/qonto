---
name: QontoUpdate
description: Fenêtre de travail locale qui prépare le dossier comptable du mois, société par société, dans la langue visuelle d'une app Mac.
colors:
  bg: "#f5f5f7"
  bg-dark: "#1c1c1e"
  cell: "#ffffff"
  cell-dark: "#2c2c2e"
  elev: "#ffffff"
  elev-dark: "#323234"
  fill: "rgba(118,118,128,.12)"
  fill-dark: "rgba(118,118,128,.24)"
  fill-2: "rgba(118,118,128,.07)"
  fill-2-dark: "rgba(118,118,128,.14)"
  label: "#1d1d1f"
  label-dark: "#f5f5f7"
  label-2: "#6e6e73"
  label-2-dark: "#aeaeb2"
  label-3: "#747479"
  label-3-dark: "#a1a1a6"
  sep: "rgba(60,60,67,.14)"
  sep-dark: "rgba(84,84,88,.55)"
  sep-strong: "rgba(60,60,67,.3)"
  sep-strong-dark: "rgba(120,120,128,.6)"
  accent: "#0071e3"
  accent-dark: "#0b74e5"
  accent-text: "#0066cc"
  accent-text-dark: "#64b2ff"
  accent-fill: "rgba(0,113,227,.1)"
  accent-fill-dark: "rgba(10,132,255,.18)"
  green: "#1d7f37"
  green-dark: "#32d74b"
  green-icon: "#28b350"
  green-icon-dark: "#32d74b"
  green-fill: "rgba(52,199,89,.14)"
  green-fill-dark: "rgba(50,215,75,.16)"
  orange: "#a95600"
  orange-dark: "#ffb340"
  orange-icon: "#f29100"
  orange-icon-dark: "#ff9f0a"
  orange-fill: "rgba(255,159,10,.16)"
  orange-fill-dark: "rgba(255,159,10,.18)"
  red: "#c9150c"
  red-dark: "#ff6961"
  red-icon: "#ff3b30"
  red-icon-dark: "#ff453a"
  red-fill: "rgba(255,59,48,.11)"
  red-fill-dark: "rgba(255,69,58,.16)"
  bar: "rgba(245,245,247,.78)"
  bar-dark: "rgba(28,28,30,.78)"
  scrim: "rgba(0,0,0,.26)"
  scrim-dark: "rgba(0,0,0,.5)"
  glyph-blue: "#0a7cff"
  glyph-gray: "#8e8e93"
  mono-adn-dev: "#5856d6"
  mono-adn-group: "#a04fb5"
  mono-solio: "#137a91"
  on-color: "#ffffff"
typography:
  large-title:
    fontFamily: "-apple-system, BlinkMacSystemFont, \"SF Pro Text\", \"Helvetica Neue\", sans-serif"
    fontSize: "28px"
    fontWeight: 700
    lineHeight: 1.15
    letterSpacing: "-0.022em"
  amount:
    fontFamily: "-apple-system, BlinkMacSystemFont, \"SF Pro Text\", \"Helvetica Neue\", sans-serif"
    fontSize: "20px"
    fontWeight: 700
    lineHeight: 1.1
    letterSpacing: "-0.015em"
    fontFeature: "\"tnum\""
  sheet-title:
    fontFamily: "-apple-system, BlinkMacSystemFont, \"SF Pro Text\", \"Helvetica Neue\", sans-serif"
    fontSize: "18px"
    fontWeight: 700
    lineHeight: 1.45
    letterSpacing: "-0.012em"
  row-title:
    fontFamily: "-apple-system, BlinkMacSystemFont, \"SF Pro Text\", \"Helvetica Neue\", sans-serif"
    fontSize: "15px"
    fontWeight: 600
    lineHeight: 1.45
    letterSpacing: "-0.005em"
  cell-title:
    fontFamily: "-apple-system, BlinkMacSystemFont, \"SF Pro Text\", \"Helvetica Neue\", sans-serif"
    fontSize: "14.5px"
    fontWeight: 600
    lineHeight: 1.45
  body:
    fontFamily: "-apple-system, BlinkMacSystemFont, \"SF Pro Text\", \"Helvetica Neue\", sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.45
    fontFeature: "\"tnum\""
  secondary:
    fontFamily: "-apple-system, BlinkMacSystemFont, \"SF Pro Text\", \"Helvetica Neue\", sans-serif"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: 1.45
  control:
    fontFamily: "-apple-system, BlinkMacSystemFont, sans-serif"
    fontSize: "13px"
    fontWeight: 600
    lineHeight: 1
  caption:
    fontFamily: "-apple-system, BlinkMacSystemFont, \"SF Pro Text\", \"Helvetica Neue\", sans-serif"
    fontSize: "12px"
    fontWeight: 500
    lineHeight: 1.45
  tag:
    fontFamily: "-apple-system, BlinkMacSystemFont, \"SF Pro Text\", \"Helvetica Neue\", sans-serif"
    fontSize: "11.5px"
    fontWeight: 600
    lineHeight: 1.45
  mono:
    fontFamily: "ui-monospace, \"SF Mono\", Menlo, monospace"
    fontSize: "12px"
    fontWeight: 400
    lineHeight: 1.6
rounded:
  tag: "5px"
  glyph: "7px"
  control: "8px"
  monogram: "9px"
  drop: "10px"
  group: "12px"
  sheet: "14px"
  pill: "999px"
spacing:
  hair: "4px"
  xs: "6px"
  sm: "8px"
  md: "10px"
  cell-gap: "14px"
  cell-x: "16px"
  section: "18px"
  bar-x: "20px"
  sheet-x: "24px"
  page: "28px"
components:
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.on-color}"
    typography: "{typography.control}"
    rounded: "{rounded.control}"
    padding: "0 15px"
    height: "30px"
  button-tinted:
    backgroundColor: "{colors.accent-fill}"
    textColor: "{colors.accent-text}"
    typography: "{typography.control}"
    rounded: "{rounded.control}"
    padding: "0 15px"
    height: "30px"
  button-danger:
    backgroundColor: "{colors.red-fill}"
    textColor: "{colors.red}"
    typography: "{typography.control}"
    rounded: "{rounded.control}"
    padding: "0 15px"
    height: "30px"
  button-plain:
    backgroundColor: "{colors.fill}"
    textColor: "{colors.label}"
    typography: "{typography.control}"
    rounded: "{rounded.control}"
    padding: "0 15px"
    height: "30px"
  toggle:
    backgroundColor: "{colors.fill}"
    textColor: "{colors.label}"
    rounded: "{rounded.control}"
    padding: "0 12px"
    height: "30px"
  toggle-pressed:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.on-color}"
    rounded: "{rounded.control}"
    padding: "0 12px"
    height: "30px"
  group:
    backgroundColor: "{colors.cell}"
    rounded: "{rounded.group}"
  cell:
    padding: "13px 16px"
  monogram:
    textColor: "{colors.on-color}"
    rounded: "{rounded.monogram}"
    size: "36px"
  chip:
    backgroundColor: "{colors.fill}"
    textColor: "{colors.label-2}"
    typography: "{typography.caption}"
    rounded: "{rounded.pill}"
    padding: "2px 9px"
  chip-ok:
    backgroundColor: "{colors.green-fill}"
    textColor: "{colors.green}"
  chip-warn:
    backgroundColor: "{colors.orange-fill}"
    textColor: "{colors.orange}"
  chip-info:
    backgroundColor: "{colors.accent-fill}"
    textColor: "{colors.accent-text}"
  badge-missing:
    backgroundColor: "{colors.red-fill}"
    textColor: "{colors.red}"
    typography: "{typography.tag}"
    rounded: "{rounded.pill}"
    padding: "2px 8px"
  badge-done:
    backgroundColor: "{colors.green-fill}"
    textColor: "{colors.green}"
  badge-retry:
    backgroundColor: "{colors.accent-fill}"
    textColor: "{colors.accent-text}"
  banner:
    backgroundColor: "{colors.red-fill}"
    textColor: "{colors.red}"
    rounded: "{rounded.group}"
    padding: "12px 16px"
  sheet:
    backgroundColor: "{colors.elev}"
    rounded: "{rounded.sheet}"
    width: "min(660px, calc(100% - 32px))"
  bar:
    backgroundColor: "{colors.bar}"
    height: "48px"
    padding: "0 20px"
---

# Design System: QontoUpdate

## Overview

**Creative North Star : « Le panneau Réglages du mois »**

QontoUpdate est une fenêtre de travail, pas un site : une seule colonne de listes groupées sur un fond gris système, comme un panneau de Réglages macOS. Tout ce qui compte se lit en une passe de haut en bas : le mois (grand titre), l'action (deux cellules), puis l'état de chaque société, puis le journal replié. La couleur ne décore rien ; elle porte un état (bleu système pour l'action et le travail en cours, vert, orange et rouge pour le résultat), toujours doublée d'un libellé et d'une icône dessinée.

La densité est celle d'un outil personnel utilisé une fois par mois : cellules de 13 px de marge verticale, textes secondaires en 13 px, rien au-dessus de 28 px. La profondeur vient des surfaces (fond, cellule, feuille) bien plus que des ombres. Le mouvement est court, sur une seule courbe de décélération, et toujours interrompable. Clair et sombre suivent `prefers-color-scheme` à partir des mêmes rôles de tokens ; l'interface ne charge aucune ressource distante.

L'identité visuelle de Qonto n'est pas reprise (ni logo ni couleurs) : Qonto est la banque utilisée, pas la marque de l'outil.

**Key Characteristics:**
- Police système uniquement (`-apple-system`), chiffres tabulaires partout.
- Listes groupées arrondies (12 px) sur fond gris, séparateurs fins alignés sur le texte.
- Un seul accent, le bleu système ; vert, orange, rouge réservés aux états.
- Icônes en SVG au trait (1,7), jamais en emoji ni en caractère.
- Une feuille modale centrée pour la seule décision demandée à l'utilisateur.

## Colors

Couleurs système Apple en deux jeux (clair, sombre) basculés par `prefers-color-scheme` ; chaque rôle a son équivalent `-dark` dans les tokens.

### Primary
- **Bleu système** (`accent`, #0071e3 / sombre #0b74e5) : fond du bouton primaire, bouton à bascule enfoncé, barre de progression, roue « en cours », pastille d'état « En cours », bord de la zone de dépôt survolée, case à cocher (`accent-color`).
- **Bleu texte** (`accent-text`, #0066cc / sombre #64b2ff) : liens, flèches de navigation du mois, texte des boutons teintés, étiquette « en cours », indications « clique pour… ». Toujours ce token pour du texte bleu, jamais `accent`.
- **Voile bleu** (`accent-fill`) : fond du bouton teinté, de la puce « en attente de décision », du badge « à rechercher », de la note de feuille, de la zone de dépôt survolée.

### Secondary (états)
Chaque état a trois tons : **texte** (contraste ≥ 4,5:1), **icône** (plus saturé, pour les SVG et pastilles) et **voile** (fond de puce, badge ou bandeau).
- **Vert succès** (`green` / `green-icon` / `green-fill`) : société terminée sans problème, puce « jointes », badge « justifiée », résumé de feuille complet.
- **Orange à vérifier** (`orange` / `orange-icon` / `orange-fill`) : société avec points à vérifier, puce « sans justificatif », barre de progression et pastille pendant l'attente de décision, cause « partielle », lignes `att` du journal.
- **Rouge échec** (`red` / `red-icon` / `red-fill`) : société en échec, bandeau global, bouton danger, badge « manquante », messages de refus, lignes `err` du journal.

### Tertiary (identité des lignes)
- **Monogrammes de société** : indigo ADN-Dev (`mono-adn-dev`), violet ADN-Group (`mono-adn-group`), sarcelle Solio (`mono-solio`), texte blanc. Couleurs fixes, identiques en clair et en sombre (blanc ≥ 4,9:1 sur chacune).
- **Pictogrammes de cellule** : bleu (`glyph-blue`) pour « Générer le mois », gris (`glyph-gray`) pour « Joindre les justificatifs ».

### Neutral
- **Fond** (`bg`, #f5f5f7 / #1c1c1e) : fond de fenêtre.
- **Cellule** (`cell`, #ffffff / #2c2c2e) : groupes, journal.
- **Surface élevée** (`elev`, #ffffff / #323234) : feuille modale.
- **Label** (`label`), **label secondaire** (`label-2`), **label tertiaire** (`label-3`) : titre, texte de soutien, icônes et états inactifs.
- **Remplissages** (`fill`, `fill-2`) : `fill` pour boutons neutres, puces neutres, piste de progression, étiquettes de source ; `fill-2` pour les survols de ligne et les fichiers déposés.
- **Séparateurs** (`sep`, `sep-strong`) : `sep` pour les filets entre cellules et sous la barre ; `sep-strong` pour le tiret de la zone de dépôt et le barré d'une cause résolue.
- **Barre** (`bar`) et **voile modal** (`scrim`) : translucides.

### Named Rules
**La règle de l'accent unique.** Le bleu système est la seule couleur d'action. Vert, orange et rouge ne servent jamais à décorer ni à appeler à l'action : ils disent un état.

**La règle des trois tons.** Un état s'écrit en `-icon` sur une icône, en texte coloré (`green`, `orange`, `red`) sur du texte, et en `-fill` sous une puce ou un badge. Ne jamais poser un `-icon` sur du texte.

**La règle du libellé.** Aucune couleur d'état seule : elle accompagne toujours un mot (« 2 points à vérifier », « manquante ») et une icône de forme différente (cercle coché, triangle, cercle barré).

## Typography

**Display Font :** police système (`-apple-system`, BlinkMacSystemFont, « SF Pro Text », Helvetica Neue)
**Body Font :** la même
**Label/Mono Font :** `ui-monospace`, SF Mono, Menlo (références de transaction et journal)

**Character :** une seule famille, la police du Mac ; la hiérarchie vient de la taille et de la graisse (400, 500, 600, 700), jamais d'une seconde famille. Chiffres tabulaires (`font-variant-numeric: tabular-nums`) sur tout le document, pour que montants et compteurs ne sautent pas.

### Hierarchy
- **Large title** (700, 28 px, 1,15, −0,022em) : le mois traité, seul titre de niveau 1.
- **Amount** (700, 20 px, 1,1, −0,015em) : montant d'une transaction dans la feuille.
- **Sheet title** (700, 18 px, −0,012em) : titre de la feuille modale.
- **Row title** (600, 15 px, −0,005em) : nom de société. **Cell title** (600, 14,5 px) : titres de cellule (actions, progression, résultat). Journal fermé : 600, 14 px.
- **Body** (400, 14 px, 1,45) : texte courant.
- **Secondary** (400, 13 px) : sous-lignes, descriptions de cellule (≤ 62ch), causes et messages ; en-tête de groupe « Sociétés » en 600, 13 px, `label-2`.
- **Control** (600, 13 px, 1) : boutons ; 500, 13 px pour les boutons à bascule.
- **Caption** (500, 12 px) : puces ; 12,5 px pour la zone de dépôt, le texte de refus et l'état de la barre.
- **Tag** (600, 11,5 px ; 11 px pour l'étiquette de source d'un message) : badges et étiquettes de source, en casse normale.
- **Mono** (400, 12 px, 1,6) : journal et références.

### Named Rules
**La règle de la casse de phrase.** Tout s'écrit en casse de phrase, y compris les badges et en-têtes de groupe. Pas de majuscules espacées.

## Layout

Une colonne centrée de 880 px maximum (marges 28 px, 40 px en bas), sous une barre collante de 48 px. Les blocs s'empilent avec 18 px d'écart : période, message de refus, bandeau, résultat, actions ou progression, en-tête « Sociétés », liste des sociétés, journal.

- **Cellule** : grille `30px | 1fr | auto` (pictogramme, texte, bouton), 14 px d'écart, 13 × 16 px de marge. Le séparateur commence à 60 px, aligné sur le texte, pas sur le bord.
- **Ligne de société** : grille `36px | 1fr | 24px | 14px` (monogramme, texte, icône d'état, chevron), séparateur à 66 px, ou 99 px quand la case à cocher est visible.
- **Feuille** : centrée, 64 px sous le haut, largeur `min(660px, 100% − 32px)`, hauteur max `100vh − 84px` ; en-tête et pied fixes, liste qui défile seule (`overscroll-behavior: contain`).
- **Étroit (≤ 700 px)** : marges 20 × 14 px, le bouton d'une cellule passe sous le texte, le pied de feuille et l'en-tête de transaction passent en une colonne, le montant et son badge s'alignent à gauche sur une ligne.
- Textes longs : noms de société et de fichier tronqués par une ellipse sur une ligne ; références, détails et journal coupés n'importe où (`overflow-wrap: anywhere`).

## Elevation & Depth

Profondeur par surfaces d'abord : fond gris, cellule blanche (gris plus clair en sombre), feuille encore au-dessus. Les ombres sont rares et ont chacune un rôle.

### Shadow Vocabulary
- **Contact de groupe** (`box-shadow: 0 1px 2px rgba(0,0,0,.04)`) : sous les groupes en clair, presque invisible ; il détache la cellule blanche du fond.
- **Feuille** (`--sheet-shadow`) : `0 28px 64px -14px rgba(0,0,0,.3), 0 2px 10px rgba(0,0,0,.08)` en clair ; `0 28px 64px -14px rgba(0,0,0,.7), 0 0 0 1px rgba(255,255,255,.06)` en sombre (le filet clair remplace l'ombre que le fond sombre avale).
- **Liseré d'icône d'app** (`inset 0 0 0 .5px rgba(0,0,0,.15)`) : uniquement sur l'icône de la barre.

### Named Rules
**La règle du verre unique.** Seule la barre est translucide (`backdrop-filter: blur(20px) saturate(180%)` sur `bar`) ; elle devient opaque avec `prefers-reduced-transparency`. Aucune autre surface en verre.

## Shapes

Coins continus et doux, qui grandissent avec la surface : 5 px (étiquettes), 7 px (pictogrammes de cellule), 8 px (boutons, fichiers, anneau de focus), 9 px (monogrammes), 10 px (zone de dépôt), 12 px (groupes, bandeau, journal), 14 px (feuille), pilule (puces, badges, étiquette « en cours »). Les contrôles ronds (flèches du mois, fermeture de feuille) sont des cercles de 30 et 28 px. Pas de bordure autour des surfaces : les filets `sep` séparent, ils n'encadrent pas. Seule exception, la zone de dépôt en tirets 1,5 px.

## Components

### Barre
- Collante, 48 px, fond `bar` translucide flouté, filet `sep` dessous.
- À gauche : icône d'app (carré 22 px, coins 6 px, dégradé vertical bleu, coche SVG blanche) et « QontoUpdate » en 600, 13 px.
- À droite : état du lancement, pastille de 7 px + texte 12,5 px `label-2`, annoncé (`aria-live="polite"`) : Prêt (`label-3`), En cours (`accent`), Ta décision est attendue (`orange-icon`), Terminé (`green-icon`).

### Titre de période
- Flèches précédent/suivant : cercles de 30 px, chevron `accent-text`, survol `fill-2`, pression `scale(.92)`, désactivées en `label-3` à 45 %.
- Titre : le mois en grand titre, suivi d'un petit chevron `label-3` ; un `select` natif transparent couvre tout le titre (opacité 0, 16 px pour éviter le zoom), si bien que le clic ouvre le menu système. Survol `fill-2`, coins 8 px ; le focus clavier du `select` dessine l'anneau sur le titre (`:has(select:focus-visible)`).
- Mois en cours : étiquette pilule « en cours » (`accent-fill`, `accent-text`, 600, 12 px) ; la cellule « Générer le mois » est alors masquée.
- Refus sous le titre (« Coche au moins une société dans la liste. ») en `red`, 13 px, `role="alert"`.

### Groupe et cellule
- Groupe : fond `cell`, coins 12 px, ombre de contact.
- Cellule : pictogramme 30 px (coins 7 px, couleur pleine, SVG blanc 17 px), titre 14,5 px/600, sous-titre 13 px `label-2`, bouton à droite.
- En-tête de groupe : « Sociétés », 600, 13 px, `label-2`, décalé de 16 px pour s'aligner sur le contenu des cellules.

### Boutons
- **Forme** : 30 px de haut, 0 × 15 px, coins 8 px, 600 13 px, icône SVG 13 px possible.
- **Primaire** : `accent` + blanc ; survol `brightness(1.08)`. Une action principale par vue (« Générer », « Continuer »).
- **Teinté** : `accent-fill` + `accent-text` ; survol voile à 17 %. Action secondaire (« Joindre », « Ouvrir la décision »).
- **Danger** : `red-fill` + `red`, avec un carré plein SVG pour « Arrêter » ; « Arrêter ici » dans la feuille.
- **Neutre** : `fill` + `label`.
- **Pression** : `scale(.96)` en 0,1 s. **Désactivé** : `aria-disabled="true"`, opacité 0,38, curseur interdit ; le bouton reste focalisable et la cause est écrite dans la ligne de refus sous le titre, jamais un bouton grisé muet.

### Progression
- Remplace le groupe d'actions pendant un lancement. Titre « Génération de … » ou « Justificatifs de … », sous-ligne « Société · n sur N [· en attente de ta décision] ».
- Piste 4 px `fill`, coins 2 px ; remplissage `accent` animé par `scaleX` (0,6 s), orange (`orange-icon`) pendant une décision. Boutons « Ouvrir la décision » (teinté, si la feuille est fermée) et « Arrêter » (danger).

### Bandeau et résultat
- **Bandeau global** : `red-fill` + `red`, coins 12 px, 12 × 16 px, icône d'échec, 13,5 px, `role="alert"` ; seulement pour une erreur ou un avertissement global.
- **Résultat** : cellule avec icône de 26 px (cercle coché `green-icon`, triangle `orange-icon`, cercle barré `red-icon`), titre (« Octobre 2026 généré », « Arrêté à ta demande ») et décompte « n sans problème · n à vérifier · n en échec ».

### Ligne de société
- **Case à cocher** native à gauche (17 px, `accent-color`), masquée pendant un lancement.
- **Monogramme** : carré 36 px, coins 9 px, couleur propre à la société, deux lettres blanches 700 13 px ; à 35 % d'opacité si la société n'est pas sélectionnée.
- **Nom** (15 px/600) et **sous-ligne** (13 px `label-2`, `orange` si à vérifier, `red` si échec), les deux sur une ligne avec ellipse. Une indication « · clique pour … » en `accent-text` s'ajoute quand la ligne ouvre la feuille.
- **Compteurs** : « Amazon » en 600 12 px `label-2`, puis des puces pilule 12 px/500 (neutre, `ok` vert « jointes », `warn` orange « sans justificatif », `info` bleu « en attente de décision ») ; elles apparaissent en `pop`.
- **Icône d'état** (22 px, dans 24 px), remplacée avec `swap` :

| État | Sous-ligne | Icône | Couleur |
| --- | --- | --- | --- |
| Attente | « En attente » | cercle en pointillés | `label-3` |
| En cours | « En cours… » ou « En attente de ta décision » | arc qui tourne (0,9 s) | `accent` |
| OK | « Terminé, zip copié » / « Terminé, tout est joint » | cercle coché | `green-icon` |
| À vérifier | « n points à vérifier » | triangle | `orange-icon`, sous-ligne `orange` |
| Échec | « Échec : cause » | cercle barré | `red-icon`, sous-ligne `red` |
| Non sélectionnée | « Non sélectionnée » | tiret | `label-3`, monogramme à 35 %, pas de compteurs |

- **Dépliage** : chevron `label-3` qui tourne de 90° ; le détail s'ouvre par `grid-template-rows` 0fr → 1fr (0,34 s). Il liste les messages avec icône 16 px, titre 600, détail `label-2` avec liens `accent-text`, étiquette de source (`fill`, 11 px, coins 5 px). La ligne n'est cliquable (survol `fill-2`, `aria-expanded`) que si elle a des messages ou ouvre la feuille.

### Feuille « Justificatifs manquants »
- Dialogue modal (`role="dialog"`, `aria-modal`), voile `scrim`, surface `elev`, coins 14 px, ombre de feuille. En-tête : titre 18 px, intro 13 px `label-2`, note éventuelle (`accent-fill`, coins 8 px), bouton fermer rond 28 px (`fill`).
- **Transaction** : séparée par un filet `sep`. En tête, étiquette de source (`fill`, 11,5 px/600, coins 5 px), référence en mono 12 px, date ; à droite, montant 20 px/700 et badge (« manquante » rouge, « justifiée » vert, « à rechercher » bleu). Cause en 13,5 px (`orange` si partielle, `red` si manquante, barrée en `label-3` une fois résolue). Liens externes `accent-text` avec flèche SVG 11 px.
- **Boutons à bascule** : 30 px, 0 × 12 px, coins 8 px, 500 13 px, `fill` + `label`, survol voile `label` à 13 % ; enfoncé (`aria-pressed="true"`) en `accent` + blanc avec une coche qui apparaît. « Joindre un fichier » est un `label` qui contient l'`input` fichier masqué (anneau via `:focus-within`).
- **Fichiers** : liste de lignes `fill-2`, coins 8 px, icône document `accent-text`, nom en ellipse, taille 12 px `label-2`, « Retirer » en lien `accent-text` ; chaque ligne arrive en `rise`.
- **Zone de dépôt** : tirets 1,5 px `sep-strong`, coins 10 px, texte 12,5 px `label-3` « ou glisse ici un PDF, JPG ou PNG (15 Mo max) » ; au survol d'un glisser, bord `accent`, fond `accent-fill`, texte `accent-text`. Refus de fichier sous la zone en `red`, 12,5 px, `role="alert"`.
- **Pied** : toujours visible sous la liste qui défile, filet `sep` au-dessus, résumé à gauche (`green` en 600 quand tout est justifié, liste `red` sinon), « Arrêter ici » (danger) et « Continuer » (primaire) à droite, refus sur toute la largeur.

### Journal
- `details` natif dans une surface `cell` coins 12 px, résumé « Journal » 600 14 px + compte 13 px `label-2`, chevron qui tourne.
- Contenu en mono 12/1,6 `label-2`, 220 px de haut max avec défilement, filet `sep` au-dessus ; lignes d'erreur `red`, d'attention `orange` ; vide : « Rien pour l'instant. » en police système.

### Mouvement
Une seule courbe, `--ease: cubic-bezier(.32,.72,0,1)` (décélération forte, type ressort sans rebond), et des durées courtes : pression 0,1 s, survols 0,15 s, `swap` 0,25 s, `rise` 0,26 s, `pop` et chevron 0,3 s, dépliage 0,34 s, feuille 0,42 s (opacité 0,25 s), voile 0,28 s, progression 0,6 s. Le contenu n'est réécrit que s'il change (`setHTML`), pour que les animations ne se rejouent pas à chaque lecture d'état. Tout passe par `transform`, `opacity` ou les couleurs ; seul le dépliage anime `grid-template-rows`.

### Accessibilité
- **`prefers-reduced-motion: reduce`** : toutes les animations coupées, transitions limitées à l'opacité et aux couleurs, la feuille apparaît en fondu sans glisser, la roue « en cours » est figée (l'arc et le libellé suffisent).
- **`prefers-reduced-transparency: reduce`** : barre opaque sur `bg`, sans flou.
- **Focus** : anneau de 3 px en `accent` à 50 %, décalé de 1 px, coins 8 px, sur `:focus-visible` ; porté par le titre pour le `select` et par le bouton à bascule pour l'envoi de fichier. À l'ouverture de la feuille, le focus va sur son titre, la page et la barre passent en `inert`, Échap ferme, et le focus revient à l'élément d'origine.
- **Contrastes** : texte ≥ 4,5:1 sur sa surface dans les deux thèmes ; les tons `-icon` sont réservés aux icônes (≥ 3:1). Les états changeants sont annoncés (`aria-live`, `role="alert"`), les icônes décoratives en `aria-hidden`.

## Do's and Don'ts

### Do:
- **Do** prendre chaque couleur dans les variables de `static/app.css` et lui donner un équivalent sombre dans le bloc `prefers-color-scheme: dark`.
- **Do** écrire les états avec la règle des trois tons (texte, icône, voile) et toujours un libellé qui dit la cause.
- **Do** dessiner les icônes en SVG inline au trait (`stroke-width` 1,7, extrémités rondes), 13 à 22 px, couleur via `currentColor`.
- **Do** garder une seule courbe (`--ease`) et des durées sous 0,45 s (hors barre de progression), et vérifier le rendu avec `prefers-reduced-motion`.
- **Do** tronquer les noms par une ellipse sur une ligne et laisser les références se couper (`overflow-wrap: anywhere`).
- **Do** désactiver un bouton d'action par `aria-disabled` (il reste focalisable) et écrire la cause à côté, plutôt que par `disabled` muet.

### Don't:
- **Don't** charger de police, script, image ou feuille de style distants : l'interface doit marcher hors réseau.
- **Don't** utiliser un emoji ou un caractère comme icône (✓, ⚠, ×, •) : seulement des SVG.
- **Don't** mettre de dégradé sur du texte ; le seul dégradé autorisé est celui de l'icône d'app dans la barre.
- **Don't** écrire en majuscules espacées (`text-transform: uppercase` + `letter-spacing`), même pour un badge ou un en-tête.
- **Don't** ajouter de néon, de halo coloré ni d'ombre colorée ; les ombres sont noires et limitées au vocabulaire ci-dessus.
- **Don't** reprendre le logo ou les couleurs de Qonto.
- **Don't** poser du texte en `-icon` ou en `accent` : le texte bleu est `accent-text`, le texte d'état est `green`, `orange` ou `red`.

## Before the PR

À dérouler dès que `templates/index.html` ou `static/app.css` change.

1. **Détecteur** : `impeccable detect --json templates/index.html static/app.css` rend `[]` (ou chaque alerte restante est justifiée dans la PR).
2. **Thèmes et largeurs** : clair **et** sombre, à 1280 px et à 760 px ; 760 px ne franchit pas la bascule étroite (≤ 700 px), donc vérifier aussi une largeur sous 700 px.
3. **États du lancement** :
   - attente (rien de lancé, cases cochées) ;
   - en cours (roue, barre bleue, sous-ligne « n sur N ») ;
   - décision ouverte avec un refus (fichier d'un autre type ou de plus de 15 Mo, réponse refusée par le serveur) puis feuille fermée et rouverte depuis la progression et depuis la ligne ;
   - fin avec une société orange et une rouge, toutes deux dépliées ; fin arrêtée.
4. **Données réelles** : noms et fichiers très longs (ellipse, pas de débordement), 0 transaction (« Aucune transaction ce mois-ci ») et 12 transactions dans la feuille (défilement de la liste, pied toujours visible).
5. **Mois en cours** : étiquette « en cours », « Générer le mois » absent, « Joindre » seul proposé.
6. **Aucune société cochée** : boutons à 0,38, cause affichée sous le titre (« Coche au moins une société dans la liste. »), clic sans effet.
7. **Réduction des animations** : `prefers-reduced-motion` (rien ne glisse, roue figée) et `prefers-reduced-transparency` (barre opaque).
8. **Clavier** : tabulation visible partout, menu des mois au clavier, Échap ferme la feuille et rend le focus.
9. **Réseau** : onglet Réseau de l'inspecteur, aucune requête hors `localhost:8000`.
