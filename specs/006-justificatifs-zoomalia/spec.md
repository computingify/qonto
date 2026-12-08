# Spec 006 — Justificatifs Zoomalia

Statut : **arbitrages Z1 à Z3 tranchés le 08/12/2026** (Z1 : proposition retenue ; Z2 et Z3 : l'autre option). Pas de nouvel écran :
une source de plus dans la carte « Décision justificatifs » et une ligne de
plus dans le récapitulatif → résumé dans le dialogue, pas de `resume.html`.
Prolonge les specs 001 (Amazon), 002 (Bouygues, Free) et 004 (connexion sans
rechargement) : même socle `sources.Step`, même session Chrome, mêmes règles de
décision.

## Constat

### Débits

Relevé Qonto du 01/01/2024 au 08/12/2026 (lecture seule) :

| Société | Débits Zoomalia | Sans justificatif |
| --- | --- | --- |
| adn dev | 21 (50,08 € → 423,14 €), environ tous les 6 à 8 semaines | 1 : 14/11/2026, 173,94 € |
| Solio | 3 (62,97 €, 107,50 €, 55,98 €) | 0 |
| ADN Group | 0 | — |

- Tous par carte (`operation_type` `card`), tous au débit.
- Libellé : `Zoomalia` ou `HPY*ZOOMALIA.COM` (HPY = le prestataire de paiement) ;
  contrepartie `Zoomalia` ou vide. **Référence vide** : aucune clé exacte côté
  Qonto.
- **Un seul compte Zoomalia** sert aux deux sociétés : la commande
  `SE2648171801` (Solio, 22/09/2026) est dans la même liste que celles d'adn dev.
- Les justificatifs joints à la main depuis octobre 2024 s'appellent
  `Facture_n_<n° de commande>.pdf` (nom donné par l'impression en PDF du
  navigateur), parfois avec un suffixe (`Facture_n_SE2648207699_chien.pdf`).
  Avant, un fichier `i` sans extension. Aucune erreur constatée.

### Espace client (exploration du 08/12/2026, session connectée)

1. Connexion : `www.zoomalia.com/login/?connexion=1`, derrière une protection
   Cloudflare. Après la connexion : `/compte/dashboard/`.
2. « Mes commandes » : `/mesachats/commandes/`. Chaque commande porte un lien
   « Facture » (bloc `.order-invoice`) vers
   `/mesachats/voirfacture/id/<n° de commande>`, ouvert en pop-up. La page
   liste au moins 20 commandes, d'octobre 2024 à novembre 2026 (pagination et
   affichage des dates et montants dans la liste : **à relever** pendant
   l'implémentation, voir Z-F2).
3. La facture est une **page HTML** (environ 7 ko, une image : le logo),
   **sans PDF serveur**. On l'enregistre aujourd'hui avec « Imprimer →
   Enregistrer en PDF ». Contenu (commande `NO2649040989`) :
   - « Le 16/11/2026 · Facture n° FA26111449040989 · Commande n° NO2649040989 » ;
   - tableau `#facture` (lignes, remises, port), tableau `#totaux` :
     Total HT 144,95 € · Montant TVA 28,99 € · Total TTC 173,94 € ·
     **Net à Payer 173,94 €** ;
   - « Date d'échéance : 14/11/2026 ».
4. Sans session, `/mesachats/commandes/` et `/mesachats/voirfacture/…`
   redirigent vers `/login/?r=…` (vérifié après déconnexion).

**Association** : le débit du 14/11/2026 (173,94 €) est la commande
`NO2649040989`. Le **Net à payer** est égal au montant et la **date
d'échéance** est égale à la date du débit (`emitted_at`). La date de la facture
(16/11) est postérieure au débit : elle ne sert pas au rapprochement.

## Ce qu'on propose

Une source **« Zoomalia »** après Free, dans la même carte de décision.

### Z-F1 — Repérer les transactions sans justificatif

- Libellé ou contrepartie normalisés contenant `ZOOMALIA`.
- Même tri qu'en 001 et 002 : **dans la période** → Z-F2, **hors période** →
  signalée seulement.
- Un crédit Zoomalia (remboursement) n'est jamais ignoré : il part en décision
  « Forme de transaction inconnue ».

### Z-F2 — Retrouver la facture

1. Ouvrir `/mesachats/commandes/` et lire les numéros de commande des liens
   `voirfacture` (toutes les pages s'il y a une pagination).
2. Ouvrir les factures **de la plus récente à la plus ancienne** par un `GET`
   dans la session (`context.request`, sans navigation ni pop-up). Lire le Net
   à payer (`#totaux`), la date d'échéance, le n° de facture et le n° de
   commande. S'arrêter dès qu'une échéance est plus de 45 jours avant le
   premier débit à traiter. Chaque facture n'est lue qu'une fois par
   traitement (cache partagé par les transactions).
3. Candidates : **Net à payer égal au débit**, **échéance à 45 jours au
   plus** de la date du débit (avant ou après).
4. Exclure les commandes déjà jointes, **dans les deux sociétés** (Z1) : nom
   `Zoomalia_<n° de facture>…` ou ancien nom `Facture_n_<n° de commande>…`
   sur une autre transaction Zoomalia, ou commande déjà retenue dans ce
   traitement.
5. Résultat :
   - une seule candidate → **joindre sans rien demander**, même si son
     échéance est à plus de 3 jours du débit (Z3) ;
   - plusieurs candidates → joindre celle dont l'échéance est la plus proche
     du débit **si elle est la seule à 3 jours au plus** ; sinon décision
     « Plusieurs factures possibles » ;
   - aucune → décision.

### Z-F3 — Produire le PDF

- La page de facture lue en Z-F2 est rendue en PDF par Chrome (`page.pdf()`,
  format A4, médias « print »), dans un contexte **sans fenêtre et sans
  profil**, à partir du HTML déjà récupéré (`set_content`, adresse de base
  `https://www.zoomalia.com/` pour le logo). Le rendu ne dépend donc pas de la
  fenêtre de connexion : `page.pdf()` n'est disponible qu'en mode sans
  fenêtre.
- Nom : `Zoomalia_<n° de facture>.pdf`, ex. `Zoomalia_FA26111449040989.pdf` (Z2).
- Avant de joindre, contrôle du PDF produit : son texte (`sources.pdf_text`)
  contient le n° de commande et le Net à payer. Sinon → décision, cause
  « PDF illisible ».

### Z-F4 — Décision

Même carte que 001 et 002, source « Zoomalia », lien « Voir mes commandes
Zoomalia » (`/mesachats/commandes/`).

| Cas | Choix |
| --- | --- |
| Plusieurs factures possibles | Laisser sans justificatif · Réessayer (les n° de commande sont cités dans la cause) |
| Aucune facture (pas encore émise, plus de 45 jours) | Laisser sans justificatif · Réessayer |
| Forme inconnue (crédit) | Laisser sans justificatif · Réessayer |

Le dépôt d'un fichier (spec 003) reste possible dans tous les cas.

### Z-F5 — Connexion (règles de la spec 004)

- Navigateur ouvert seulement s'il y a une transaction Zoomalia à traiter.
- **Connecté** si `/mesachats/commandes/` reste sur cette adresse, sans renvoi
  vers `/login/`.
- **Page de connexion** : `/login/` et les pages de vérification Cloudflare
  (`/cdn-cgi/`, « challenge »).
- **Signe positif** : l'onglet est sur `www.zoomalia.com/compte/…` ou
  `/mesachats/…`, hors `/login/`. Puis **une** navigation vers
  `/mesachats/commandes/`.
- Avant la connexion, aucune navigation (D-F1) ; message de la spec 004
  après 60 s.
- Aucun identifiant stocké : la session reste dans `browser-profile/`.

### Z-F6 — Contrôle des justificatifs déjà joints (comme F4 de la spec 002)

Pour les transactions Zoomalia du mois déjà justifiées : une même facture
jointe à deux transactions (toutes sociétés, ancien ou nouveau nom) est
signalée en orange. Rien n'est modifié sur Qonto.

## Ce qu'on ne fait pas

- Pas de lecture des mails de confirmation de commande Zoomalia.
- Pas de joindre la page HTML telle quelle : Qonto et le zip attendent un PDF.
- Pas d'impression par la boîte de dialogue de Chrome (non pilotable).
- Aucune suppression ni remplacement d'un justificatif déjà joint.
- Pas de rattrapage des anciens fichiers `i` sans extension (2024).

## Risques

- **Cloudflare** bloque le navigateur piloté (captcha répété) : la connexion
  se fait à la main dans la fenêtre, comme pour Amazon. Les `GET` suivants
  partent de la même session. Si Cloudflare refuse quand même → rouge, avec la
  cause « Zoomalia refuse l'accès automatique », sans jamais joindre au hasard.
- **Deux commandes de même montant à quelques jours d'écart** : décision
  « Plusieurs factures possibles », jamais de choix arbitraire.
- **Échéance éloignée du débit, jointe sans demander (Z3)** : si une autre
  commande de même montant n'apparaît pas dans la liste (supprimée, autre
  compte), la mauvaise facture peut être jointe. Le n° de facture est cité
  dans le récapitulatif pour pouvoir le vérifier.
- **Session courte** : il faudra peut-être se reconnecter à chaque mois
  traité. Zoomalia n'est commandé que tous les 1 à 2 mois.
- **Rendu PDF** : l'en-tête et le logo peuvent différer de l'impression
  manuelle. La référence est `~/Downloads/Facture n°NO2649040989.pdf`
  (08/12/2026), à comparer au premier rendu.

## Essai réel du 08/12/2026

- **Cloudflare** refusait le Chrome piloté, même après le clic sur la case.
  Choix d'Adrien : Chrome est lancé sans les marqueurs d'automatisation
  (`--disable-blink-features=AutomationControlled`, sans `--enable-automation`),
  pour toute la session commune (`browser.py`). Le contrôle passe ensuite.
- **Session non conservée** entre deux lancements : il faut se reconnecter à
  Zoomalia à chaque génération qui a une facture à chercher (tous les 1 à 2
  mois).
- Lecture des factures par `GET` dans la session : acceptée par Cloudflare.
  Liste des commandes triée de la plus récente à la plus ancienne.
- **Logo** : son adresse est cassée chez Zoomalia (403, même connecté) ; il
  manque aussi sur l'impression manuelle. Le PDF produit a le même texte que
  la référence, sans l'en-tête et le pied de page de l'impression.
- `Zoomalia_FA26111449040989.pdf` joint au débit du 14/11/2026 (173,94 €).

## Arbitrages

- **Z1 — Sociétés** : **adn dev et Solio** ; une commande jointe d'un côté
  est exclue de l'autre.
- **Z2 — Nom du fichier** : **`Zoomalia_<n° de facture>.pdf`**. Les anciens
  `Facture_n_<commande>…` restent reconnus pour l'exclusion et le contrôle.
- **Z3 — Échéance à plus de 3 jours du débit, même montant** : **joindre
  quand même** quand il n'y a qu'une candidate.

## Tests (chaque élément de spec testé)

- Z-F1 : les 24 débits réels (libellés `Zoomalia`, `HPY*ZOOMALIA.COM`,
  contrepartie vide) reconnus ; crédit → décision ; tri dans la période /
  hors période.
- Z-F2 : lecture de la facture `NO2649040989` (fixture HTML anonymisée) →
  173,94 €, échéance 14/11/2026, `FA26111449040989` ; débit du 14/11/2026 →
  jointe ; seule candidate à 20 jours → jointe (Z3) ; deux candidates dont une
  seule à 3 jours → celle-ci ; deux candidates à plus de 3 jours → décision ;
  commande jointe sur Solio (`Zoomalia_FA…` ou `Facture_n_SE…`) → exclue ;
  arrêt de la lecture après 45 jours.
- Z-F3 : nom `Zoomalia_FA26111449040989.pdf` ; PDF sans le n° de commande →
  décision « PDF illisible ».
- Z-F5 : renvoi vers `/login/` → attente sans navigation ; `/compte/dashboard/`
  → une seule navigation vers `/mesachats/commandes/`.
- Z-F6 : même facture jointe deux fois (ancien et nouveau nom) → orange.
- Non-régression : tests 001 à 005 inchangés.
- **Essai réel** (après les tests) : session Zoomalia déconnectée, génération
  de novembre 2026 pour adn dev → connexion à la main dans la fenêtre, puis la
  facture `NO2649040989` est jointe au débit du 14/11/2026, et son PDF est
  comparé à celui de `~/Downloads`.
