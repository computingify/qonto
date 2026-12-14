# Spec 011 — Relevé du mois et journal de banque pour la comptable

Statut : **arbitrages tranchés le 14/12/2026** (voir `resume.html`). La v1 livre
F1. F2 attend le FEC des trois sociétés, demandé à la comptable.
L'imputation par compte attend le FEC des trois sociétés, demandé à la comptable.

## Constat

- Le zip du mois contient le relevé Qonto en PDF et des justificatifs nommés
  `AAAA_MM_JJ_<id>_<tiers>.<ext>`. Pour vérifier une ligne, la comptable doit
  retrouver le fichier à la main.
- Rien ne lui dit sur quel compte imputer une opération. Pour SOLIO, rien ne
  lui dit non plus qui a payé un crédit : la spec 010 ne l'apporte qu'en PDF.
- L'API Qonto donne, pour chaque transaction, le tiers nettoyé
  (`clean_counterparty_name`), le type d'opération, la catégorie, et la TVA
  (`vat_rate`, `vat_amount_cents`). La TVA est renseignée sur 442 transactions
  sur 470 pour SOLIO et sur 308 sur 479 pour ADN-Dev, sur 12 mois.
- Le tiers d'une transaction revient souvent : sur septembre–novembre 2026, il
  était déjà apparu dans les 9 mois précédents pour 77 % des transactions
  d'ADN-Dev et 65 % de celles de SOLIO.
- La comptable importe déjà un CSV : celui des ventes de GuestFlow
  (`Jour;Mois ;Année;Journal;Pièce;Libellé de l'écriture;Compte;Débit;Crédit`,
  latin-1, comptes sur 8 chiffres, comptes clients `C<NOM>`).
- La pré-comptabilité de Qonto (Espace Qontable) est écartée : elle exporte vers
  Sage GE, ACD, Quadra, Cegid Loop, MyUnisoft, Agiris et Pennylane, et
  l'imputation ne sort pas par l'API. MEG est écarté par Adrien.

## Ce qu'on propose

Deux nouveaux fichiers dans le zip de chaque société, pendant « Générer le
mois » seulement.

### F1 — Le relevé lisible : `Releve_<SOCIETE>_AAAA-MM.html`

- Un seul fichier autonome : aucun script, aucune police, aucune image
  distante. Il s'ouvre sans réseau dans Edge, Chrome, Firefox ou Safari.
- **En-tête** : société, mois, compte (IBAN masqué), solde au premier jour,
  total des crédits, total des débits, solde au dernier jour. Le solde de fin
  calculé est **contrôlé** par rapport au solde Qonto de la dernière opération
  (`settled_balance`) : « Identique au relevé Qonto », sinon un écart signalé.
- **Une ligne par opération**, dans l'ordre du relevé, avec :
  - la date et le **n° de pièce** (`BQ-AAMM-NNN`), repris dans le CSV et dans
    le nom du justificatif téléchargé ;
  - le tiers, et en dessous le type, les 4 derniers chiffres de la carte, la
    note et la référence ;
  - le **compte comptable** proposé (8 chiffres) et son libellé. Avant le FEC,
    le compte vient du plan comptable général, tiré de la catégorie Qonto, et
    porte « PCG ». Après le FEC, ce sont ses comptes à elle (F2). Un compte
    incertain porte « à vérifier » avec sa raison ;
  - la TVA (montant et taux) ;
  - le montant (crédits en vert, avec un signe +) ;
  - un **bouton pour voir le justificatif**, avec le nombre de justificatifs
    s'il y en a plusieurs. Sans justificatif, une icône rouge, et la raison dans
    le panneau quand elle est connue (laissé sans justificatif à la génération).
- **SOLIO** : le détail GuestFlow de la spec 010 se déplie sous le crédit
  (client, séjour ou vente, facture, commission, paiements d'un lot CB).
- **Fiche comptable** en tête du panneau : pièce, journal `BQ`, date
  d'opération (`emitted_at`) et date de valeur (`settled_at`), compte et
  libellé, HT, TVA (taux et montant) et TTC, moyen de paiement et porteur de
  la carte, solde après l'opération (`settled_balance`, pour le pointage),
  référence Qonto.
- **Récapitulatif** en bas du relevé :
  - la TVA déductible du mois par taux (base HT et TVA) ;
  - les totaux par compte, en contrepartie du compte banque, avec la TVA en
    44566, ou en 44562 pour une immobilisation.
- **Panneau du justificatif** à droite de la liste, sans masquer la liste.
  PDF dans un cadre, photo en image. On passe d'un justificatif à l'autre
  (← →), d'une opération à l'autre (↑ ↓), « Ouvrir dans un onglet », et
  Échap ferme. Sur un écran étroit, le panneau prend tout l'écran.
- **Télécharger** l'original d'un justificatif, nommé `<pièce>_<tiers>.<ext>`.
  **Tout télécharger** produit un zip de tous les justificatifs, assemblé dans
  le navigateur, sans compression et sans bibliothèque externe.
- **Filtres** : Tout, À vérifier, Sans justificatif, Encaissements GuestFlow,
  avec leur compte. Une recherche porte sur le tiers, le compte et le montant.
- Le fichier suit le DESIGN.md du projet, en clair et en sombre.
- **Justificatifs intégrés** au fichier (arbitrage 1). Chacun est rangé dans
  son propre bloc base64 (`<script type="application/octet-stream">`) et n'est
  décodé qu'au clic : le fichier s'ouvre vite malgré son poids.
- **Tous les formats** :
  - PDF : cadre `blob:`, affiché par le lecteur du navigateur, octets
    d'origine conservés ;
  - JPEG, PNG, GIF, WebP : balise `<img>` ;
  - HEIC, HEIF, TIFF : convertis en PNG sans perte à la génération,
    l'original restant téléchargeable ;
  - texte et XML : affichés en texte ;
  - tout autre format : le panneau dit qu'il ne peut pas l'afficher, et
    « Télécharger » reste disponible.
  Le test d'acceptation ouvre un justificatif de chaque format dans Chromium,
  Firefox et WebKit.
- **Optimisation sans jamais dégrader** :
  - JPEG : `jpegtran -copy all -optimize -progressive`, sans perte et en
    gardant l'EXIF, donc l'orientation ;
  - PNG : recompression sans perte ;
  - PDF : octets d'origine, non modifiés.
  Chaque image optimisée est décodée et **comparée pixel par pixel** à
  l'originale : au moindre écart, ou si elle n'est pas plus légère, on garde
  l'originale. Un justificatif présent deux fois n'est intégré qu'une fois.
- **Mesures** (SOLIO, novembre 2026, 41 justificatifs) :
  - fichiers d'origine : 15,4 Mo ;
  - gain de l'optimisation JPEG : 3,4 %, avec 0 pixel différent ;
  - HTML : environ 20 Mo, à cause de la base64 ;
  - **zippé : 15,2 Mo**, contre 15,0 Mo pour le zip actuel.
- Arbitrage 2 : **questions de la comptable**. Une icône par ligne pour écrire
  une question, puis « Copier mes questions » produit un texte daté, avec le
  tiers et le montant, à coller dans un mail. Rien n'est envoyé, rien n'est
  gardé après fermeture.

### F2 — Le journal de banque imputé : `BQ_<SOCIETE>_AAAA-MM.csv`

- Même format que le CSV des ventes de GuestFlow, avec le journal `BQ`. Une
  écriture équilibrée par opération : le compte banque contre la contrepartie,
  plus la TVA si le FEC montre que c'est sa pratique. La colonne `Pièce` porte
  le nom du justificatif dans le zip.
- L'imputation suit cet ordre de priorité :
  1. Crédits SOLIO : le compte client `C<NOM>` donné par GuestFlow
     (spec 010), le même que dans le journal des ventes ;
  2. virements entre ADN-Dev, ADN-Group et SOLIO, reconnus par l'IBAN ;
  3. tiers déjà imputé dans le FEC, appris en rapprochant les lignes de banque
     du FEC des transactions Qonto (date et montant exact) ;
  4. nouveau tiers : catégorie Qonto convertie en compte, avec « à vérifier » ;
  5. sinon, compte d'attente 471, avec « à vérifier ».
- **Validation avant le premier envoi** : on rejoue l'exercice clos et on
  compare ligne à ligne avec le FEC. Le taux de bonnes imputations est mesuré
  et montré à Adrien.
- Dans l'app, sous chaque société : « Imputation : N sûres · M à vérifier ».

## Ce qu'on ne fait pas

- Pas de saisie dans le relevé : il se lit. L'imputation se corrige dans le
  logiciel de la comptable.
- Rien n'est écrit sur Qonto (ni étiquette, ni note) ni dans GuestFlow.
- Pas d'envoi automatique du zip.
- Pas de pré-comptabilité Qonto, pas de MEG.

## Risque

- **Taille du zip** si les justificatifs sont intégrés : environ 20 Mo pour
  SOLIO en novembre, environ 6 Mo une fois les photos réduites.
- **Imputation fausse mais présentée comme sûre** : le test sur le FEC mesure
  ce risque avant tout envoi. Tout ce qui ne vient pas des étapes 1 à 3 porte
  « à vérifier ».
- **Le FEC n'arrive pas** : F1 se livre sans lui, avec la catégorie Qonto
  (arbitrage 3).

## Arbitrages

Tranchés le 14/12/2026 :
1. Justificatifs **intégrés** au relevé. Précision du même jour : **jamais
   dégradés**, donc pas de réduction à 1600 px, seulement une optimisation sans
   perte.
2. Questions de la comptable depuis le relevé : **oui**.
3. **Relevé d'abord**, puis l'imputation affinée et le CSV après le FEC. Sur
   demande d'Adrien, le relevé montre dès la v1 un n° de compte, tiré du PCG.

4. Justificatifs **uniquement dans le relevé HTML**, avec « Télécharger » et
   « Tout télécharger ». Les fichiers de justificatifs ne sont plus mis dans
   le zip.

### Conséquences de l'arbitrage 4

- Le zip du mois contient : le relevé Qonto en PDF, `Releve_<SOCIETE>_AAAA-MM.html`,
  les relevés Bourse Direct (ADN-Group), le PDF et le CSV des encaissements
  (SOLIO, spec 010), puis `BQ_<SOCIETE>_AAAA-MM.csv` quand F2 sera livrée.
- Le relevé HTML porte désormais les justificatifs à lui seul. S'il ne peut
  pas être produit, la société passe en **rouge** : le zip n'est pas copié,
  et la cause est affichée. On ne se rabat jamais sur un zip sans
  justificatifs.
- Avant de copier le zip, l'outil vérifie que chaque justificatif téléchargé
  depuis Qonto est bien dans le HTML (nombre de fichiers et empreinte SHA-256
  des octets d'origine). Au moindre écart, la société passe en rouge.
- « Télécharger » rend le PDF à l'octet près. Une image rendue a les mêmes
  pixels que l'originale, mais elle a pu être optimisée sans perte. Le nom du
  fichier reprend le n° de pièce.
- « Joindre les justificatifs » ne change pas : rien n'est produit hors de
  Qonto.
