# Spec 011 — Relevé du mois et journal de banque pour la comptable

Statut : F1 livrée (PR #14). F2 **à valider** (voir `resume-f2.html`) : les FEC
sont arrivés le 14/12/2026.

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

### F2 — Le FEC du mois pour ACD : `<SIREN>FEC<AAAAMMJJ>.zip`

Mise à jour du 14/12/2026, après réception des FEC (ADN-Dev et SOLIO :
exercices au 30/09/2025 et au 30/09/2026 ; ADN-Group : 2025 et 2026). Le
logiciel du cabinet est **ACD**.

#### Ce que montrent les FEC

- Le journal de banque est `BQ` (« QONTO »), compte banque `51200000`. ADN-Group
  a aussi `BD` (Bourse Direct, `51201000`), hors du périmètre de F2.
- Le cabinet **retape chaque ligne du relevé** : les libellés sont réécrits à la
  main (« HOTEL DE VACHANT » pour « HOTEL DE VERCHANT »). C'est environ 430
  lignes par an pour SOLIO, 410 pour ADN-Dev.
- Une écriture de banque fait presque toujours 2 lignes : `51200000` contre le
  **compte de tiers** `401` + auxiliaire `F<CODE>` (fournisseur) ou `411` +
  `C<CODE>` (client). La charge et la TVA sont saisies depuis la facture, dans
  le journal `AC`, puis lettrées avec la banque. Seules les opérations sans
  facture vont directement en charge ou en compte de bilan : rémunération
  `64400000`, URSSAF `64610000`, prévoyance, assurance auto, TVA `44551000`, IS
  `44400000`, frais bancaires `62780000`, intérêts `76800000`, comptes courants
  `455…`, virements internes `58000000`.
- Les codes auxiliaires suivent une logique (254 codes lus) :
  - **client personne** : `C` + les 6 premières lettres du nom de famille, sans
    accent ni espace (`CLEGOFF` pour Le Goff, `CVANDER` pour Van der Berg,
    exemples inventés). C'est déjà la règle de GuestFlow ;
  - **client organisme** : `C` + le premier mot significatif (`CAVISTO`,
    `CRELAIS`, `CSATILLIEU` pour la commune de Satillieu) ;
  - **fournisseur** : `F` + le premier mot significatif du nom, articles et
    formes juridiques ôtés (`FGOOGLE`, `FLEROY`, `FBIOCOOP`, `FCHARPAIL`),
    parfois le nom entier collé (`FMONDIALRELAY`) ou un sigle (`FPDP`
    Pressoir du Pilat) ; au plus 13 caractères ;
  - quelques comptes **fourre-tout** : `FREST` (restaurants), `FHOTEL`,
    `FPARKING`, `FDIVERS`.
- **Rapprochement FEC ↔ Qonto** par montant exact et date de valeur
  (`settled_at`, ±7 jours) : 637/637 écritures SOLIO, 833/833 ADN-Dev, 33/33
  ADN-Group. La date de l'écriture est la date de valeur.
- Les codes `411 C<CODE>` des encaissements SOLIO sont tous (57/57) ceux du
  journal des ventes importé depuis GuestFlow.

#### Ce qu'on produit : un FEC du mois, à importer dans ACD avec ses justificatifs

Demande d'Adrien du 14/12/2026 : « la totale », banque, achats, ventes et
GuestFlow, pour automatiser au maximum.

- **Format** : ACD importe un FEC zippé avec ses pièces jointes (« Outils >
  Importation > Interface générique > Importer », option « Reprise des pièces
  jointes »). C'est ce que font Pennylane, iPaidThat et Libeo pour ACD. On
  produit donc `<SIREN>FEC<AAAAMMJJ>.zip` par société : le FEC du mois (même
  forme que celui que le cabinet nous a envoyé : 18 colonnes, tabulation,
  latin-1, CRLF, dates `AAAAMMJJ`, virgule décimale, comptes de tiers en
  `CompteNum` 401/411 + `CompAuxNum`) et un PDF par pièce.
- **Justificatifs** : ACD ne rattache que des PDF. Une photo est mise dans un
  PDF **sans réencodage** (le JPEG est embarqué tel quel, mêmes pixels). Un seul
  PDF par pièce, nommé `<PieceRef>.pdf` (voir « Fiabilité de l'import dans ACD »).
- **Journaux** :
  1. `BQ` (banque) : `51200000` contre la contrepartie, comme décrit plus bas.
  2. `AC` (achats), pour chaque débit qui a un justificatif et dont la
     contrepartie est un `401` : `401 F<CODE>` au crédit (TTC), la charge et la
     TVA au débit. Le compte de charge et le compte de TVA sont ceux de la
     **dernière** facture de ce fournisseur dans le FEC. La TVA vient de Qonto,
     sauf si la dernière facture de ce fournisseur était sans TVA : alors 0.
     Fournisseur nouveau : pas d'écriture d'achat, le cabinet la saisit depuis
     le PDF joint à la banque. Deviner la charge par la catégorie Qonto ne
     tombe juste que pour 20 % (SOLIO) et 12 % (ADN-Dev) des premières
     factures : trop peu pour la proposer.
     Si la dernière facture avait plusieurs comptes de charge ou plusieurs
     taux, on propose le premier, avec « (à vérifier) ».
  3. `VT` ADN-Dev : les factures émises dans Qonto (`client_invoices` : numéro,
     date d'émission, HT, TVA, PDF). `411 C<CODE>` / `70600000` / `44571200`,
     comme dans le FEC. Une facture annulée n'est pas reprise.
  4. `VT` SOLIO : les ventes GuestFlow, les mêmes écritures que le CSV des
     ventes d'aujourd'hui, avec la facture en PDF quand GuestFlow en a une.
     Il faut une route signée `/connector/accounting/v1/sales` côté GuestFlow,
     sur le modèle de celle des encaissements (spec à écrire dans GuestFlow).
     Le CSV des ventes n'est alors plus à importer à part.
- **Lettrage** : la banque et l'achat (ou la vente) d'une même opération
  portent la même lettre (`EcritureLet`), le cabinet n'a plus à lettrer.
- **Ce qui n'est pas sûr** (arbitrage 5) : la meilleure proposition, avec
  « (à vérifier) » à la fin du libellé.
- **Tiers nouveau** (arbitrage 9) : on crée son code avec la logique du
  cabinet, et on le signale partout. Dans le FEC : « (nouveau compte) » à la
  fin du libellé, `CompAuxLib` = le nom en capitales. Dans le relevé HTML : la
  marque « Nouveau compte », le code proposé, et le filtre « Nouveaux comptes ».
  ACD crée le compte à l'import ; le cabinet peut le renommer avant.
- **Plusieurs comptes pour un tiers** : on prend le **dernier utilisé**, par
  ordre de date (règle d'Adrien, 14/12/2026). La ligne est sûre si ce compte
  représente au moins 90 % des imputations passées de ce tiers.
- **Doublons** (arbitrage 10) : ACD ne détecte pas les doublons. F2 démarre
  avec **décembre 2026** (envoyé début janvier 2027) : c'est le premier mois
  exporté en FEC, et jusqu'à novembre 2026 rien ne change (Adrien, 14/12/2026). L'app garde la trace des mois
  exportés et refuse d'en refaire un sans le dire en rouge.

#### La banque : comment chaque ligne est imputée

- L'imputation, dans cet ordre :
  1. **Encaissement SOLIO** : `411 C<CODE>` de chaque client, tiré du détail
     GuestFlow (spec 010), une ligne par client. → **sûr**.
  2. **Encaissement d'une facture ADN-Dev** : `411` du client de la facture
     Qonto payée. → **sûr**.
  3. **Tiers déjà imputé** dans les FEC (clé : tiers Qonto nettoyé et sens de
     l'opération) : le dernier compte utilisé, avec les autres comptes vus et
     leur nombre quand il y en a plusieurs.
  4. **Remboursement à Adrien** : toujours « à vérifier » (le vrai fournisseur
     est sur la facture jointe, pas dans Qonto), à condition que **les trois**
     conditions soient réunies :
     - le nom du tiers contient **tous les mots** d'un nom configuré, **un par un
       et dans n'importe quel ordre** : une seule entrée « Adrien Jouve » couvre
       tous ses comptes et le compte joint (« JOUVE ADRIEN », « ADRIEN JOUVE
       BANQUE POSTALE », « MONSIEUR JOUVE ADRIEN OU MADEMOISELLE… »), mais pas
       « Jouve Frères SARL » ;
     - l'opération porte un **justificatif** (joint dans Qonto ou déposé dans
       l'application) ;
     - sa **référence ne contient pas « salaire »** (sans tenir compte des
       accents ni de la casse).
     Un virement de salaire (pas de justificatif, ou référence « Salaire
     dirigeant ») ne remplit pas ces conditions : il suit le chemin normal, étapes
     3 et 5 (compte appris dans les FEC du cabinet, donc « sûr » si l'historique
     est constant). La catégorie Qonto n'est pas utilisée, elle n'est pas fiable.
  5. **Tiers nouveau** : `401 F<CODE>` (débit) ou `411 C<CODE>` (crédit),
     code construit avec la logique du cabinet, « (nouveau compte) ». Avant de
     créer un code, on cherche le tiers parmi les comptes existants par son
     nom (`CompAuxLib`, mêmes mots significatifs, ou l'un contenu dans
     l'autre) : « Castorama » retrouve `FCASTO`, repris avec « (à vérifier) ».
     Si le code construit est déjà pris par un autre tiers, on ajoute un
     chiffre (« Brico Leclerc » donne `FBRICO2`, `FBRICO` étant Brico Dépôt).
  6. **Aucun nom exploitable** (tiers Qonto vide) : `47100000`, « à vérifier ».
- Les FEC se rangent dans `fec/<societe>/` (dossier ignoré par git, jamais
  mis dans le zip). L'outil lit tous les fichiers à chaque génération. Une
  transaction présente dans deux FEC prend l'imputation du plus récent. On ne
  les y copie pas à la main : on les dépose dans l'onglet « FEC du cabinet ».

#### Onglet « FEC du cabinet » (demande d'Adrien du 15/12/2026)

Maquette : `maquette-import-fec.html`. Même principe que l'import de Boursicot.

- La barre de l'app porte deux onglets : « Mois » (l'écran actuel, inchangé) et
  « FEC du cabinet ».
- **Dépôt** : glisser-déposer ou choix de fichiers, plusieurs à la fois, `.txt`
  ou `.zip` (chaque FEC du zip est lu), les trois sociétés en vrac. La société
  se reconnaît au SIREN en tête du nom (`<SIREN>FEC<AAAAMMJJ>`), comparé aux
  `qonto.<société>.siren` de `confidential.json` ; la date du nom est la
  clôture de l'exercice.
- **Contrôle avant rangement** : 18 colonnes nommées selon la norme, dates
  lisibles, chaque écriture équilibrée. Un fichier refusé n'est pas rangé ; la
  raison s'affiche en rouge.
- **Résultat par fichier** :
  - « Importé » : exercice nouveau ;
  - « Remplacé » : nouvelle version d'un exercice déjà connu (même société, même
    clôture). L'ancienne est remplacée pour ne pas apprendre deux fois ;
  - « Déjà importé » : contenu identique à un fichier déjà rangé (empreinte
    SHA-256 du contenu, quel que soit le nom). On le dit avec la date du premier
    import, et on ne fait rien d'autre ;
  - « Refusé », avec la raison.
- **Ce que l'outil connaît** : par société, les exercices rangés (clôture,
  date de réception, nombre d'écritures et de tiers), le SIREN, et l'état :
  « À jour », « Aucun FEC », « SIREN manquant » (avec la clé à ajouter).
- **Rappel trimestriel** (choix d'Adrien) : pastille sur l'onglet et chip
  « FEC du trimestre à demander » sur la société quand le dernier FEC reçu a
  plus de 3 mois.
- **Retirer** (choix d'Adrien) : bouton « Retirer » sur chaque exercice, avec
  confirmation ; le fichier quitte `fec/<société>/`.
- **Imports précédents** : l'historique des dépôts, du plus récent au plus
  ancien, gardé dans `fec/imports.json`.

#### Fiabilité de l'import dans ACD (demande d'Adrien du 15/12/2026)

« Je ne veux pas qu'elle fasse notre débugger. » Tout ce qui peut se vérifier
de notre côté l'est avant le premier envoi :

- **Même dialecte que les FEC du cabinet** : ses FEC sont des exports d'ACD.
  Le FEC du mois reprend exactement leur forme, lue sur le plus récent :
  intitulés et ordre des colonnes, séparateur, encodage, fins de ligne, format
  des dates et des montants, longueur des comptes généraux, forme des codes
  auxiliaires, longueur maximale des `PieceRef`. Un test vérifie que notre FEC
  relu avec le lecteur des FEC du cabinet redonne les mêmes écritures.
- **Contrôle de conformité avant écriture** (règles de l'article A47 A-1 du LPF,
  celles de l'outil Test Compta Démat de la DGFiP) : 18 colonnes dans l'ordre,
  champs obligatoires remplis, dates valides et dans le mois, `EcritureNum`
  continus par journal, chaque écriture équilibrée, `CompAuxNum` et
  `CompAuxLib` ensemble ou absents, `EcritureLet` et `DateLet` ensemble ou
  absents, montants positifs avec deux décimales, `Montantdevise`/`Idevise`
  vides, libellés sans tabulation ni retour à la ligne, transcriptibles dans
  l'encodage. Une anomalie bloque le FEC (en rouge, avec la ligne fautive) ;
  le relevé et le zip du mois partent quand même.
- **Pièces jointes** : ACD rattache un PDF à une écriture par son nom, qui doit
  être exactement la référence de la pièce. Chaque pièce a donc **un seul** PDF
  nommé `<PieceRef>.pdf` ; plusieurs justificatifs d'une même pièce sont
  fusionnés dans ce PDF, dans l'ordre. `PieceRef` n'utilise que des lettres,
  chiffres et tirets. Un test vérifie que chaque PDF du zip correspond à une
  `PieceRef` du FEC, et que chaque PDF est lisible.
- **Pas de doublon côté ACD** : ACD ne détecte pas les doublons. Le registre des
  mois exportés interdit de refaire un mois.
- **Essai à blanc avant janvier** : une fois les FEC du cabinet déposés et les
  SIREN remplis, l'outil produit le FEC d'un mois passé (novembre 2026) sans
  l'inscrire au registre. On le passe au contrôle de conformité, et on compare
  ses imputations à ce que le cabinet a réellement saisi ce mois-là. Les écarts
  sont corrigés avant le premier envoi.
- Reste invérifiable de notre côté : le paramétrage propre au dossier ACD du
  cabinet. Le premier import reste « à l'essai », mais il ne doit rien révéler
  que les contrôles ci-dessus auraient pu trouver.
- **Relevé HTML** : le compte affiché devient celui du cabinet (`401 · FGOOGLE`,
  libellé du FEC). La marque « PCG » ne reste que si aucun FEC n'est présent.
  « À vérifier » donne sa raison.
- **Présentation du relevé inspirée d'ACD, restylée** (demande d'Adrien du 14/12/2026,
  « au plus proche de ce qu'ils connaissent ») : la grille reprend l'écran
  « Saisie Intégration des relevés bancaires » d'ACD Banque, vu sur la fiche
  produit officielle, restylé (demande du 14/12/2026 : « conserver l'esprit
  […] comme si l'outil avait été restylé »). La structure d'ACD reste ;
  l'habillage est moderne, en clair et en sombre. La maquette de référence est
  la section « Ce que la comptable reçoit » de `resume-f2.html`. On y retrouve :
  - en en-tête, `Journal` et `Compte` en étiquettes jaune pâle (rappel des
    champs jaunes d'ACD), des pastilles à case « Sûres / À vérifier / Nouveaux
    comptes » avec leur nombre, qui servent de filtres, et le solde initial ;
  - la grille `état | Date | Pièce | Compte | Libellé | Dépense | Recette |
    Relevé | PJ | Complément`, codes de compte en police à chasse fixe,
    colonne Relevé teintée, lignes aérées sans quadrillage, ligne choisie
    sur voile bleu avec une barre à gauche, navigation au clavier ;
  - en bas, la légende des états, le total des dépenses et des recettes, le
    solde final, le solde final du relevé Qonto et l'écart (pastille verte
    « Équilibré » à 0,00).
  Sous la grille, les écritures générées pour la ligne choisie s'affichent comme
  une saisie : `Jnl | Date | Pièce | Compte | Intitulé | Libellé | Débit |
  Crédit | Let.`, avec les pièces jointes. Ça remplace la présentation Apple
  de F1 pour ce fichier seulement. L'app QontoUpdate garde son style. Ni le
  logo ni le nom d'ACD n'apparaissent.
- Dans l'app, sous chaque société : « Imputation : N sûres · M à vérifier ».

#### Mesures (rejeu de l'exercice clos au 30/09/2026)

On rejoue chaque mois de l'exercice en n'apprenant que des FEC qu'on aurait eus
à cette date, puis on compare avec ce que le cabinet a réellement saisi.

| FEC reçu | SOLIO sûr (dont faux) | ADN-Dev sûr (dont faux) |
| --- | --- | --- |
| une fois par an | 48 % (0 %) | 59 % (1 %) |
| **chaque trimestre** | **63 % (1 %)** | **68 % (2 %)** |
| chaque mois | 67 % (1 %) | 69 % (2 %) |

Le reste est « à vérifier ». Le premier exercice de SOLIO ne couvre que 8 mois :
le rythme annuel sera meilleur dès 2027. Avec le dernier compte utilisé au lieu
du plus fréquent, la proposition est juste pour 71 % des lignes de SOLIO
(68 % avant) et 75 % de celles d'ADN-Dev (77 % avant) ; les lignes sûres ne
changent pas.

**Achats** (même rejeu, FEC trimestriel) : sur 313 achats de SOLIO et 278
d'ADN-Dev retrouvés dans Qonto, l'écriture sort entièrement juste (compte et
TVA) pour 40 % et 49 %. Le fournisseur est nouveau pour 22 % et 11 %. La TVA de
Qonto est celle du cabinet dans 7 cas sur 10 ; les écarts viennent des factures
sans TVA (Qonto suppose 20 %) et d'arrondis d'un centime.

**Ventes ADN-Dev** : 31 factures sur 32 du FEC sont identiques dans Qonto
(numéro, date, TTC).

**Codes de tiers nouveaux** (rejoué sur la première apparition de chaque
tiers) : la règle fournisseur retrouve le code exact du cabinet pour 63
fournisseurs sur 138 (SOLIO) et 31 sur 66 (ADN-Dev). Les autres sont surtout
une troncature différente (`FCASTORAMA` pour `FCASTO`, `FINTERMARCHE` pour
`FINTER`), sans conséquence : le compte est juste nouveau. Côté clients SOLIO,
Qonto ne donne que la plateforme (Booking, Airbnb, Stripe) : le code vient du
nom du voyageur, fourni par GuestFlow avec la même règle que le cabinet.

## Ce qu'on ne fait pas

- Pas de saisie dans le relevé : il se lit. L'imputation se corrige dans le
  logiciel de la comptable.
- Rien n'est écrit sur Qonto (ni étiquette, ni note) ni dans GuestFlow.
- Pas d'envoi automatique du zip.
- Pas de pré-comptabilité Qonto, pas de MEG. Qonto exporte vers ACD, mais le
  compte de chaque tiers s'y règle à la main : il n'apprend pas des FEC.
- Pas d'écriture d'achat pour un fournisseur jamais vu ni pour un débit sans
  justificatif.
- Pas de compte de charge deviné pour un fournisseur nouveau.

## Risque

- **Taille du zip** si les justificatifs sont intégrés : environ 20 Mo pour
  SOLIO en novembre, environ 6 Mo une fois les photos réduites.
- **Imputation fausse mais présentée comme sûre** : 1 à 2 % des lignes au
  rejeu. Elle se voit chez le cabinet au lettrage : le `401` ne se lettre avec
  aucune facture.
- **Les FEC sont des données sensibles** : ils restent sur le Mac, dans un
  dossier ignoré par git, et ne sortent jamais dans le zip.
- **Liaison des PDF dans ACD** non documentée publiquement : le premier zip
  est importé à l'essai par le cabinet avant tout usage réel.
- **Ventes SOLIO** : dépendent d'une route à ajouter dans GuestFlow. Sans
  elle, le FEC sort sans le journal `VT` de SOLIO, et le CSV des ventes reste
  importé à part comme aujourd'hui.
- **Aucun FEC présent** : pas d'export pour ACD, le relevé garde le compte PCG.
- **Compte nouveau en double** : si le cabinet suit déjà ce tiers sous un autre
  code, l'import crée un second compte. C'est pour ça que chaque compte nouveau
  porte « (nouveau compte) » dans le libellé et une marque dans le relevé.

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
  (SOLIO, spec 010), puis le FEC zippé quand F2 sera livrée.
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

5. (F2) Ce qui n'est pas sûr : **la meilleure proposition**, avec
   « (à vérifier) » à la fin du libellé. (Le `47100000` pour un tiers jamais
   vu est remplacé par l'arbitrage 9.)
6. (F2) FEC demandé au cabinet **chaque trimestre**.
7. (F2) Plusieurs comptes pour un tiers : **le dernier utilisé**.
8. (F2) **La totale** : banque, achats, ventes ADN-Dev et ventes GuestFlow,
   dans un FEC zippé avec les justificatifs.
9. (F2) Tiers nouveau : **code déduit de la logique du cabinet**, signalé
   « Nouveau compte » dans le relevé et « (nouveau compte) » dans le FEC.
10. (F2) Doublons : F2 **démarre avec décembre 2026**, envoyé début janvier 2027.
11. (F2) Route des ventes GuestFlow : **oui**, réalisée dans une session
    GuestFlow à partir du prompt fourni le 14/12/2026.
12. (F2) Versements Mollie : **journal Mollie complet** (Adrien, 15/12/2026),
    voir « Avenant du 15/12/2026 ».

## Avenant du 15/12/2026 — contrat `/sales` tel que livré (GuestFlow PR #1334)

La route livrée diffère du contrat du 14/12/2026. Le client s'y aligne :

- **Erreurs** : 400 `INVALID_MONTH`, 401 `UNAUTHENTICATED` (jamais de 403),
  503 `JOURNAL_UNAVAILABLE` = « export des ventes indisponible » (jamais un
  mois sans ventes) ; le refus « compte boissons manquant » est rendu tel quel.
  Toute erreur : journal des ventes SOLIO absent du FEC, avertissement visible.
- **Champs** : `reservationId` est un nombre ou `null` (même valeur que
  `allocations[].reservationId` de `/receipts`) ; `reservationNumber` (chaîne
  ou `null`) sert à l'affichage seulement, jamais à une jointure ; `ledgerKey`
  (chaîne ou `null`) ; `paymentIds` vaut `[]`, jamais `null` ; `journal` vaut
  `VT` ou le code du journal Mollie réglé dans GuestFlow. Une écriture sans
  `journal` valide (2 à 4 lettres ou chiffres) est écartée avec un
  avertissement.
- **Pas de PDF de vente** : plus d'appel à `/sales/<pieceRef>/pdf`
  (`invoice.hasPdf` vaut toujours `false`). Les justificatifs viennent de
  l'import Qonto, joints aux transactions.
- **Journaux** : chaque écriture va dans le journal donné par `journal`,
  jamais en `VT` d'office. Le journal Mollie a pour `JournalLib` « MOLLIE »,
  se range entre `VT` et `AC`, numérotation continue comme les autres.
- **Versements Mollie (arbitrage 12)** : les écritures « lien payé »
  (`…-MOLL-AAMM`, débit compte d'attente Mollie / crédit 411) et « frais »
  (`MOLF-…`) sont reprises. Les écritures « versement reçu » (`MOLV-…`) ne
  sont **jamais écrites** (leur ligne banque est déjà dans le journal Qonto),
  mais elles servent à reconnaître le crédit Qonto du versement : montant
  exact du débit banque, date de valeur à ±7 jours. Ce crédit est alors imputé
  au **compte d'attente Mollie** (le compte crédité par l'écriture `MOLV`),
  opération sûre, et non plus en 411 par client d'après `/receipts` : le 411
  est déjà crédité par « lien payé ». Un `MOLV` sans crédit Qonto en face :
  avertissement. L'option GuestFlow « Exporter les versements Mollie reçus »
  doit rester cochée.
- **Lettrage** d'un crédit (allocation `/receipts`) avec les ventes :
  `paymentId` non nul → toutes les écritures dont `paymentIds` le contient ;
  sinon → toutes les écritures de même (`reservationId`, `ledgerKey`), les deux
  non nuls. Un paiement peut produire plusieurs écritures (taux de TVA,
  paiement en plusieurs morceaux) : crédits et écritures reliés forment un
  groupe, lettré d'une seule lettre si, pour le client, la somme des lignes
  411 des écritures égale la somme des contreparties 411 ; sinon rien n'est
  lettré. Une écriture « lien payé » Mollie et la vente qu'elle règle
  (même `paymentId`) sont lettrées entre elles de la même façon.
- **`pieceRef`** : reprise telle quelle (latin-1, ≤ 24 caractères), passée par
  la règle PieceRef du cabinet. L'outil ne garde aucune `pieceRef` d'un appel
  à l'autre : le passage `VHS…` ↔ `F-…` est sans effet.
- **Hors périmètre** : `reservationNumber` n'est pas affiché dans le relevé.
- **Vérification réelle** : appels sur 2026-11 et 2026-12 dès qu'Adrien a
  installé la release GuestFlow.
