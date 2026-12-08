# Spec 005 — Factures Amazon groupées, avoirs vendeur, connexion Bouygues avec code

Statut : **arbitrages E1 à E3 tranchés le 08/12/2026**. Pas de changement d'écran
(seuls des textes de cause des décisions changent) : résumé dans le dialogue,
pas de `resume.html`. Corrige les specs 001 (Amazon), 002 et 004 (Bouygues).

## Constat

### C1 — Plusieurs factures dans un même PDF Amazon

Commande **407-4567108-5291564** (novembre 2026) : le PDF téléchargé contient
**deux factures** à la suite (4 pages) :

| Facture | Référence de paiement | Total à payer |
| --- | --- | --- |
| FR647LZVTAEUD | PEGP3C88A2EFLZ5Y | 13,99 € |
| FR647LZV5AEUD | PEGP3C88A2EFLZ5Y | 28,98 € |

Le débit Qonto vaut la somme (42,97 €). `parse_invoice` (`amazon.py`) ne lit
que le premier « Total à payer » : 13,99 € → décision « facture partielle ».
Même défaut entre PDF distincts : `find_invoice` s'arrête au premier document
qui porte la référence, sans additionner les suivants.

### C2 — Avoirs (notes de crédit) émis par le vendeur

Commande **402-1401898-6041942** (remboursement Qonto de 10,90 €) : l'avoir du
menu « Facture → Note de crédit » est un document du vendeur (ruthex GmbH),
en allemand (« STORNO-RECHNUNG », « Rechnungsbetrag: -10,90 € »). Il porte le
n° de commande (« Amazon-Bestell-Nr.: 402-1401898-6041942 ») mais **aucune
référence de paiement**. L'association par référence (A5 de la spec 001)
échoue → « aucune ne porte la référence de paiement ». Les factures de
vendeurs tiers (débits) ont la même forme.

### C3 — Bouygues : code par e-mail après le mot de passe

Après l'identifiant et le mot de passe, Bouygues demande un code reçu par
e-mail. Constaté le 08/12/2026 :

1. la page du code a été **rechargée pendant la saisie** ;
2. une fois reconnecté, l'application a vu la connexion mais **n'a pas
   téléchargé la facture** : la page « Mes factures » n'était pas vraiment
   affichée.

Relevé du 08/12/2026 (profil de l'application, connexion « allégée » puis
déconnexion et reconnexion complète) :

- Pas de code demandé : le profil porte le cookie `MFATRUSTED` (navigateur
  de confiance). Le code par e-mail revient quand ce cookie a expiré.
- **`www.bouyguestelecom.fr/mon-compte…` est servi sans être connecté** :
  après la déconnexion, `/mon-compte` s'affiche puis renvoie vers
  `www.mon-compte.bouyguestelecom.fr/cas/login` ; et chaque rebond de
  connexion passe par `www.bouyguestelecom.fr/mon-compte/all/callback.html`.
- Les appels `api.bouyguestelecom.fr/personnes/…`, `/contrats/…` et le GraphQL
  avec en-tête `Authorization` (statut 200) n'arrivent **qu'une fois
  connecté**, dans la seconde qui suit le dernier rebond.

Cause de (1) : le signe positif de la spec 004 pour Bouygues est « onglet sur
`www.bouyguestelecom.fr/mon-compte/…` ». Si l'étape du code passe par une
adresse de l'espace client, l'application la prend pour une connexion réussie
et navigue vers « Mes factures » (`_after_login`), ce qui interrompt la saisie.
Cause de (2) : la liste des factures arrive par la requête GraphQL
`GetInvoices`, mais `download` clique tout de suite sur « Télécharger » dans
le tableau, sans attendre que la page l'affiche.

## Ce qu'on propose

### E-F1 — Une facture par référence de paiement, pas par PDF

- Un PDF est découpé en factures : chaque bloc commence à « Référence de
  paiement » et a son propre « Total à payer » (les pages 2 sans référence
  restent dans le bloc précédent).
- Pour une transaction, on additionne **toutes** les factures qui portent sa
  référence de paiement, quel que soit le PDF qui les contient.
- Somme égale au débit → **ok**, on joint chaque PDF concerné **une seule
  fois** (un PDF qui contient deux factures n'est joint qu'une fois).
- Somme différente → décision « partielle » comme aujourd'hui, avec le
  détail (« 2 factures : 13,99 € + 28,98 € = 42,97 € sur 50,00 € débités »).

### E-F2 — Documents du vendeur : n° de commande + montant exact (E2)

Quand aucun document ne porte la référence de paiement de la transaction, on
regarde les documents de la commande **sans référence de paiement** (factures
et avoirs de vendeurs tiers) :

- le document cite le n° de commande de la transaction ;
- son montant total, lu en valeur absolue, est **exactement** celui de la
  transaction (montant cherché parmi les intitulés connus : « Total à payer »,
  « Rechnungsbetrag », « Gesamtpreis », « Montant total », « Total »… ; à
  défaut, tout montant égal précédé d'un signe « - » pour un avoir) ;
- avoir (montant négatif ou intitulé d'avoir) pour un remboursement, facture
  pour un débit ;
- le document n'est pas déjà joint à une autre transaction de la commande.

Tout est réuni → joint automatiquement. Sinon → décision, avec « Joindre
quand même » proposé si un document de la commande n'a pas de référence.

### E-F3 — Bouygues : ne jamais naviguer pendant le code (E3)

- Signe positif remplacé : on ne considère Bouygues connecté qu'après une
  **réponse authentifiée de l'API** vue dans la session depuis le début de
  l'attente : `api.bouyguestelecom.fr`, statut 200, requête portant un
  en-tête `Authorization` (ex. `/personnes/<id>`). L'adresse de l'onglet
  (`/mon-compte…`) n'est plus un signe : le relevé montre qu'elle est servie
  avant la connexion. L'étape du
  code ne déclenche aucune navigation, quelle que soit son adresse.
- Le journal de l'application note les adresses traversées pendant l'attente
  (domaine + chemin, sans paramètres) pour diagnostiquer un prochain écart.

### E-F4 — Bouygues : attendre que « Mes factures » soit affichée

Avant de cliquer sur « Télécharger », attendre la ligne de la facture dans le
tableau (30 s). Absente → **un** rechargement de « Mes factures », nouvelle
attente de 30 s, puis erreur claire (« Facture Bouygues du … : la page Mes
factures ne s'affiche pas »), jamais une erreur technique de délai.

## Ce qu'on ne fait pas

- Pas de lecture de factures sans n° de commande ni de rapprochement « au
  montant seul » : un document qui ne cite pas la commande n'est jamais joint
  automatiquement.
- Pas de saisie automatique du code Bouygues (lecture de la boîte mail).
- Pas de changement pour Free.

## Risques

- E-F2 : les documents de vendeurs ont des formats libres (langue, intitulés).
  Un format inconnu tombe en décision, jamais en ajout au hasard.
- E-F3 : si l'espace client cesse d'appeler `api.bouyguestelecom.fr`, la
  connexion ne serait jamais détectée ; le message de la spec 004 (D-F4) reste
  le filet (« ouvre la page des factures »).

## Tests

- C1 : texte du PDF réel 407-4567108-5291564 (anonymisé) → 2 factures,
  somme 42,97 € → ok, un seul fichier joint ; somme ≠ débit → partielle avec
  le détail ; deux PDF distincts de même référence → somme, deux fichiers.
- C2 : texte de l'avoir réel 402-1401898-6041942 → ok sur le remboursement de
  10,90 € ; montant différent → décision ; n° de commande absent → décision ;
  document déjà joint à une autre transaction → non réutilisé.
- C3 : faux navigateur — onglet sur une adresse `/mon-compte/…` sans réponse
  API → aucune navigation ; réponse API 200 → une navigation ; tableau absent
  → un rechargement puis erreur claire.

## Arbitrages

- **E1** — Factures groupées (08/12/2026) : **additionner et joindre** sans
  question quand la somme est égale au débit ; sinon décision détaillée.
- **E2** — Documents de vendeur sans référence de paiement (08/12/2026) :
  **automatique pour les avoirs et les factures** (n° de commande + montant
  exact + document pas déjà joint) ; sinon décision avec « Joindre quand même ».
- **E3** — Bouygues : **observer d'abord** (08/12/2026). Adrien se connecte
  pendant que les adresses, appels API et cookies sont relevés : d'abord la
  connexion « allégée » (session récente), puis après une déconnexion, la
  connexion complète (code par e-mail attendu). Le signe de connexion de
  E-F3 est calé sur ce relevé.
