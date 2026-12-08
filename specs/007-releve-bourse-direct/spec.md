# Spec 007 — Relevé Bourse Direct téléchargé automatiquement (ADN Group)

Statut : **arbitrages B1 et B2 tranchés le 08/12/2026** (les deux : l'autre
option). Pas de nouvel écran :
une étape de plus au début du traitement d'ADN Group, mêmes pastilles et même
encadré « Problèmes détectés » → résumé dans le dialogue, pas de `resume.html`.
S'appuie sur la session Chrome commune (spec 002, `browser.py`) et sur les
règles de connexion de la spec 004.

## Constat

### Aujourd'hui

- `processSociety` (`getTransactionAttachments.py`) cherche pour ADN Group un
  fichier `pdf_*.pdf` dans `~/Downloads`, le déplace dans le dossier du mois et
  le renomme `Relevé_de_compte_Bourse_Direct.pdf`. Le relevé doit donc être
  téléchargé **à la main avant** de lancer la génération (Readme : « seule
  exception… »).
- Absent → société en rouge, « Relevé Bourse Direct introuvable ».
- Le motif `pdf_*.pdf` ne contient ni date ni compte : un ancien relevé laissé
  dans `~/Downloads` serait pris sans contrôle.
- Constaté : `2026_11_adn-group.zip` (généré le 08/12/2026) **ne contient pas**
  le relevé Bourse Direct ; ceux de septembre et d'octobre le contiennent.

### Espace client (exploration du 08/12/2026, session connectée)

1. Connexion : `https://www.boursedirect.fr/fr/login`.
2. Page « Relevés » : `/fr/page/releves`. Le contenu est une iframe
   `/priv/new/releves.php` avec deux formulaires :
   - `frmCompte`, liste `nc` : le compte. Une seule entrée :
     `1` = `508TI00085608154EUR SOCIETE ADN GROUP (Compte Titre ordinaire)`.
   - `frmRlv` (`POST /priv/new/releves.php?`, champs `nc`, `RlvCombo`) : le
     mois. `RlvCombo` = `1` pour le dernier mois clos, `2` pour le précédent…,
     23 mois disponibles (janvier 2025 → novembre 2026).
3. La réponse contient, pour le mois choisi, deux liens `ouvrePopup(…)` :
   - `releveCompte.php?nc=1&dt=<AAAAMMJJ>&type=RE` — **relevé de compte** ;
   - `releveTitres.php?nc=1&dt=<AAAAMMJJ>&type=RT` — relevé de titres
     (« EVALUATION DE PORTEFEUILLE »).
4. **`dt` est le dernier jour ouvré du mois, pas le dernier jour** : 30/10/2026
   (le 31 est un samedi), 29/05/2026, 27/02/2026, 28/11/2025… Il doit donc être
   **lu** dans la réponse, jamais calculé. Le relevé de titres, lui, est daté
   du dernier jour calendaire (31/10/2026) : chaque relevé a son propre `dt`.
   Les 23 mois ont un relevé de compte, y compris les mois sans mouvement.
5. `releveCompte.php?…&type=RE` est une page HTML ; son lien « Format PDF » est
   `releveCompte.php?nc=1&type=RE&dt=<AAAAMMJJ>&trash=/avis.pdf&pdf=1`.
   Un `GET` de cette adresse dans la session renvoie directement le PDF
   (`200`, `application/pdf`, ≈ 125 ko, une page). Même chose pour
   `releveTitres.php?nc=1&type=RT&dt=<AAAAMMJJ>&trash=/avis.pdf&pdf=1`
   (≈ 126 ko).
6. Texte du PDF (`sources.pdf_text`) : « Le 30/11/2026 », « RELEVE DE COMPTE »,
   « COMPTE N° 508TI00085608154EUR », « SOCIETE ADN GROUP », « Solde au :
   30/11/2026 ». Relevé de titres : « EVALUATION DE PORTEFEUILLE », le n° de
   compte, « Le 31/10/2026 ».

## Ce qu'on propose

### B-F1 — Une étape « Relevés Bourse Direct » en tête du traitement d'ADN Group

- Première chose faite pour ADN Group, **avant** le relevé Qonto et les
  justificatifs : si une connexion est nécessaire, elle est demandée tout de
  suite, et le reste du traitement se déroule ensuite sans intervention.
- Même session Chrome que les autres sites (`browser-profile/`) : sans
  fenêtre si la session Bourse Direct est encore valide, fenêtre affichée
  sinon (spec 002).
- Les autres sociétés ne sont pas concernées.

### B-F2 — Connexion (règles de la spec 004)

- **Connecté** si un `GET /priv/new/releves.php` dans la session (requête,
  pas de navigation de l'onglet) renvoie le formulaire `frmRlv`.
- Sinon : fenêtre affichée sur `/fr/login`, puis **aucune navigation** de
  l'onglet (D-F1) ; le même `GET` est refait toutes les 5 s comme signe
  positif. Message de la spec 004 au bout de 60 s, attente sans limite
  (bouton « Arrêter » existant).
- Aucun identifiant stocké : la session reste dans `browser-profile/`.
- Réponse sans session, relevée le 08/12/2026 : `200`, 174 octets, sans
  `frmRlv` (la page renvoie vers `/fr/actualites` dans le navigateur). Elle
  est donc bien lue comme « non connecté ». Les pages sont servies en
  `ISO-8859-15` : elles sont décodées dans le jeu de caractères annoncé.

### B-F3 — Trouver le relevé du mois

1. Compte : la liste `nc` de `frmCompte`. Une seule entrée → elle. Plusieurs →
   celle dont le libellé contient `508TI00085608154EUR` (nouvelle clé
   `bourse-direct.account` dans `confidential.json`). Aucune → rouge.
2. `POST /priv/new/releves.php?` avec `nc` et le `RlvCombo` dont le libellé
   est le mois traité (« Novembre 2026 »), lu dans la liste — pas calculé.
3. Dans la réponse, le lien `releveCompte.php?…&type=RE` donne le `dt` du
   relevé de compte, le lien `releveTitres.php?…&type=RT` celui du relevé de
   titres (B2). Chaque `dt` doit tomber dans le mois traité.
4. Mois absent de la liste (relevé pas encore publié en tout début de mois, ou
   plus de 23 mois) → rouge, cause « Relevé Bourse Direct de <mois> pas
   encore disponible ».

### B-F4 — Télécharger et contrôler les deux relevés

| Relevé | Adresse (`GET` dans la session) | Texte attendu | Fichier dans le dossier du mois |
| --- | --- | --- | --- |
| Compte | `releveCompte.php?nc=<nc>&type=RE&dt=<dt>&trash=/avis.pdf&pdf=1` | « RELEVE DE COMPTE », n° de compte, « Le <dt> » | `Relevé_de_compte_Bourse_Direct.pdf` (nom actuel, connu du comptable) |
| Titres (B2) | `releveTitres.php?nc=<nc>&type=RT&dt=<dt>&trash=/avis.pdf&pdf=1` | « EVALUATION DE PORTEFEUILLE », n° de compte, « Le <dt> » | `Relevé_de_titres_Bourse_Direct.pdf` |

- Réponse acceptée si `application/pdf` et commence par `%PDF-` ; `<dt>` est
  écrit `JJ/MM/AAAA` dans le contrôle du texte.
- Un relevé introuvable, refusé ou illisible → société en **rouge**, avec le
  relevé en cause (« Relevé de titres Bourse Direct illisible ou d'un autre
  mois »…). L'autre relevé, s'il est bon, est quand même enregistré.
- Ligne du récapitulatif : « Bourse Direct : relevé de compte du 30/11/2026,
  relevé de titres du 30/11/2026 ».

### B-F5 — Plus de dépôt manuel (B1)

Comme pour Qonto : le relevé vient de Bourse Direct ou la société est en
rouge. `manageStatement` et la recherche de `pdf_*.pdf` dans `~/Downloads`
sont supprimés ; un `pdf_*.pdf` présent dans `~/Downloads` est ignoré et
laissé en place. `manageStatement` n'ayant plus d'autre usage (aucun test ne
le couvre), il disparaît.

### B-F6 — Documentation

Readme : la section « Relevés de compte » ne présente plus Bourse Direct comme
une exception à télécharger à la main ; elle explique la connexion demandée au
début d'ADN Group, les deux relevés produits, et l'absence de repli sur
`~/Downloads`. La liste des causes rouges (« relevé Bourse Direct absent »)
est mise à jour.

## Ce qu'on ne fait pas

- Pas de saisie automatique de l'identifiant ni du mot de passe.
- Pas d'avis d'opéré ni de relevé annuel des frais.
- Pas de repli sur `~/Downloads` (B1).
- Pas de rattrapage des mois passés (novembre 2026 se régénère en relançant
  le mois).
- Aucun changement pour adn dev et Solio.

## Risques

- **Session Bourse Direct courte** : connexion à la main probablement à
  chaque génération mensuelle. Comme elle est demandée en premier, elle ne
  bloque pas le traitement plus tard.
- **Changement de la page « Relevés »** (formulaire, noms de champs, lien
  `ouvrePopup`) : rouge avec la cause exacte, jamais un relevé pris au
  hasard. Sans repli manuel (B1), le zip d'ADN Group n'est alors plus produit
  tant que le code n'est pas corrigé.
- **Contrôle anti-automatisation** à la connexion : la session tourne dans le
  Chrome installé, sans les marqueurs d'automatisation (correctif de la
  spec 006, pas encore dans `master` : l'implémentation part de `master` une
  fois la 006 fusionnée), et la connexion se fait à la main. Si Bourse Direct
  refuse quand même → rouge.
- **Relevé demandé trop tôt** (le 1er du mois) : le mois n'est pas encore dans
  la liste → rouge explicite, il suffit de relancer plus tard.

## Arbitrages

- **B1 — Dépôt manuel dans `~/Downloads`** : **supprimé**, comme pour
  Qonto : le relevé vient de Bourse Direct ou la société est en rouge.
- **B2 — Relevé de titres** : **ajouté**, `Relevé_de_titres_Bourse_Direct.pdf`
  (`type=RT`, même mécanique que le relevé de compte).

## Tests (chaque élément de spec testé)

- B-F1 : ADN Group → l'étape tourne avant `downloadStatement` ; adn dev et
  Solio → jamais appelée, aucun navigateur ouvert pour elle.
- B-F2 : réponse sans `frmRlv` → fenêtre affichée, zéro `goto` pendant N
  tours ; réponse avec `frmRlv` → passe à B-F3 sans fenêtre.
- B-F3 : fixture HTML de `releves.php` (anonymisée) → `RlvCombo` de
  « Novembre 2026 » = `1` ; réponse d'octobre → `dt` = `20261030` (pas 31) ;
  `dt` du relevé de titres d'octobre = `20261031` ; mois absent → rouge ;
  `dt` hors du mois → rouge ; plusieurs comptes → celui de la configuration.
- B-F4 : réponse HTML au lieu du PDF → rouge ; texte sans « Le 30/11/2026 »
  → rouge ; relevé de titres sans « EVALUATION DE PORTEFEUILLE » → rouge,
  relevé de compte quand même enregistré ; deux PDF corrects →
  `Relevé_de_compte_Bourse_Direct.pdf` et `Relevé_de_titres_Bourse_Direct.pdf`
  dans le dossier du mois.
- B-F5 : téléchargement en échec et `pdf_*.pdf` présent dans `~/Downloads`
  → rouge, fichier non déplacé.
- Non-régression : tests 001 à 006 inchangés.
- **Essai réel** (après les tests) : génération de novembre 2026 pour ADN
  Group, session Bourse Direct expirée → fenêtre de connexion dès le début,
  connexion à la main, puis le zip contient `Relevé_de_compte_Bourse_Direct.pdf`
  daté du 30/11/2026 (identique au PDF téléchargé le 08/12/2026) et
  `Relevé_de_titres_Bourse_Direct.pdf` daté du 30/11/2026.
