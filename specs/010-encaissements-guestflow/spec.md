# Spec 010 — Relevé des encaissements SOLIO, tiré de GuestFlow

Statut : **arbitrages tranchés le 10/12/2026** (R1→R6 comme proposés).
Résumé de décision interactif : `resume.html`. Contrat d'échange :
`contrat-v1.json` (réponse d'exemple, à copier à l'identique dans GuestFlow).

Cadrage confirmé le 10/12/2026 : on retient l'approche **« export GuestFlow +
connecteur »**. GuestFlow calcule le relevé, l'outil le récupère et le met dans
le zip. Les deux autres pistes sont écartées :
- un connecteur seul avec le compte Comptable, parce qu'il faudrait stocker un
  mot de passe et la 2FA, et recopier les règles de GuestFlow dans l'outil ;
- une note écrite par GuestFlow sur chaque crédit Qonto, parce qu'elle ne
  donne rien pour les factures encaissées le mois suivant.

## Constat

- Le zip de SOLIO contient le relevé Qonto et les justificatifs des
  transactions. Pour une bonne partie des crédits, il ne dit **ni qui a payé
  ni pour quoi** :
  - « Paiements en ligne » (`card_acquirer_online_payout`) et « Paiements en
    personne » (`card_acquirer_payout`) arrivent sans nom de client. Le
    justificatif Qonto du TPE ne donne qu'un identifiant de paiement
    (`PAIEMENTEXEMPLE1` pour les 30 € du 09/11) ;
  - les versements de Booking, GDF, Airbnb, Stripe et Mollie regroupent
    plusieurs séjours, et ils arrivent nets de commission ;
  - les acomptes et les soldes d'un même séjour arrivent sur des mois
    différents.
- Une vente facturée en fin de mois peut être encaissée le mois suivant.
  Camille Martin : facture F-2026-020 émise le 30/11, versement « Paiements
  en ligne » de 50 € le 01/12. La comptable voit la vente en novembre, ne
  trouve pas d'encaissement en face, et demande si le client a payé.
- Ces questions reviennent chaque mois (mail du 10/12/2026 : Martin, 30 € du
  09/11). Adrien y répond à la main en recoupant GuestFlow et Qonto.
- **GuestFlow a déjà la réponse.** Son plugin `online-payment/reconciliation`
  relie chaque crédit Qonto à une réservation ou à une vente hors séjour, et à
  une échéance (`bank_reconciliation_lines` : `transactionId`,
  `reservationId`, `ledgerKey`, `amountCents`). Son journal des ventes
  (`/api/accounting/sales`) connaît les factures du mois. Mais cette
  information ne sort pas de GuestFlow, et l'outil Qonto n'a aucun accès à
  GuestFlow.

## Ce qu'on propose

### F1 — GuestFlow : export « encaissements du mois » (dépôt GuestFlow)

`GET /connector/accounting/v1/receipts?month=2026-11`, en lecture seule. Il
renvoie du JSON, et rien d'autre ne s'ajoute à l'API de GuestFlow.

- **Les crédits du mois.** Ce sont tous les crédits Qonto du compte SOLIO dont
  `settledAt`, **converti en heure de Paris**, tombe dans le mois. Chacun porte :
  - `transactionId`, la date, le montant, le libellé et la référence Qonto ;
  - un **état** : `reconciled` (entièrement rapproché), `partial`
    (en partie), `unmatched` (non rapproché) ou `outside` (marqué « hors
    activité » dans GuestFlow, par exemple un apport ou un virement interne) ;
  - des **affectations** : le client, l'objet (« Séjour du 14 au 16/11 —
    Gîte X » ou « Bain nordique 08/11 17:00 »), l'échéance (acompte, solde,
    complément, lien de paiement), le montant affecté et, si une facture
    existe, son numéro Qonto et sa date ;
  - la **ventilation** de chaque affectation, quand GuestFlow la connaît :
    hébergement, taxe de séjour, prestations, commission de la plateforme
    (brut − net) ;
  - pour un lot CB (`Paiements-En-Personne-*` ou `Paiements-En-Ligne-*`) : le
    détail des paiements du lot, avec l'identifiant Qonto de chacun.
- **Les ventes du mois encaissées plus tard.** Ce sont les factures et ventes
  du mois dont l'encaissement est sur un mois suivant, avec la date et le crédit
  quand ils existent. Sinon, la mention « pas encore encaissé ».
- **Les encaissements du mois pour des ventes d'un mois précédent.** Ils sont
  repérés dans les affectations par la date de la facture ou du séjour, pour
  que la comptable fasse le lien sans chercher.
- **La fraîcheur des données** : la date de la dernière lecture Qonto par
  GuestFlow, et la liste des `transactionId` connus pour le mois.
- **Authentification :** une clé `ACCOUNTING_API_KEY` et une signature HMAC
  `ACCOUNTING_SIGNING_SECRET` (méthode, chemin avec la requête, horodatage),
  sur le modèle exact du connecteur `gate-access`
  (`plugins/gate-access/requireConnector.js`). La clé est distincte de
  `PUBLIC_API_KEY` et de `GATE_API_KEY`. Si un secret manque, tout est refusé.
  L'export ne donne accès à rien d'autre.
- Les tests de l'export sont dans GuestFlow, avec des **vecteurs de signature
  figés**, partagés avec l'outil Qonto.

### F2 — Outil Qonto : connecteur `guestflow.py`

- La configuration va dans `confidential.json`, qui est ignoré par git :
  `guestflow: { solio: { url, key, secret } }`. Seule SOLIO est concernée.
  Une société sans cette entrée n'appelle rien.
- **Seulement pendant « Générer le mois »**, après les justificatifs et avant
  le zip : appel de l'export pour le mois traité, avec un délai de 30 s.
- **Contrôle croisé, dans les deux sens :** l'outil compare la liste des
  crédits de GuestFlow aux crédits du mois qu'il lit lui-même sur Qonto, sur
  le **seul compte de l'IBAN configuré**, celui du relevé bancaire et de
  GuestFlow. Un crédit absent côté GuestFlow est signalé, car GuestFlow ne l'a
  pas encore lu. Un crédit de GuestFlow absent du relevé Qonto du mois est
  signalé aussi, de même qu'un identifiant de `knownTransactionIds` sans
  détail.
- L'adresse GuestFlow doit être en `https://`, sinon la clé circulerait en
  clair. La clé et le secret sont nettoyés des espaces et des retours à la
  ligne, comme côté GuestFlow.
- « Joindre les justificatifs » n'appelle pas GuestFlow.

### F3 — Le relevé dans le zip

- Le relevé s'appelle `Encaissements_SOLIO_2026-11.pdf`. Il est produit depuis
  du HTML avec WeasyPrint, déjà installé dans `qontoenv`. Il compte trois
  sections :
  1. **Encaissements du mois**, dans l'ordre du relevé bancaire. Chaque crédit
     montre la date, le libellé Qonto et le montant, puis en dessous « qui /
     quoi / pièce » et la ventilation. Un lot CB montre chacun de ses
     paiements. Le total est égal au total des crédits du relevé.
  2. **Ventes du mois encaissées plus tard** : par exemple « F-2026-020 —
     Camille Martin — 50,00 € — encaissée le 01/12 (Paiements en ligne) ».
  3. **À vérifier** : les crédits non rapprochés ou absents de GuestFlow. La
     section disparaît quand elle est vide.
- `Encaissements_SOLIO_2026-11.csv` contient une ligne par affectation, en
  UTF-8 avec BOM, séparateur `;` et virgule décimale. Il s'ouvre tel quel
  dans Excel.
- Le nom du client figure dans le relevé, comme sur les factures que la
  comptable reçoit déjà. Aucune autre donnée personnelle (téléphone, e-mail,
  adresse) n'y figure.

### F4 — Ce que voit Adrien dans l'app

- La ligne SOLIO garde ses icônes d'état (spec 009). Le relevé ajoute un
  compteur sous la ligne : « Encaissements : 9 rapprochés · 1 à vérifier ».
- **Orange**, avec une cause exacte pour chaque cas, quand :
  - un crédit n'est pas rapproché : « 30,00 € du 09/11 · Paiements en
    personne : non rapproché dans GuestFlow » ;
  - un crédit est absent de GuestFlow : « GuestFlow n'a pas encore lu ce
    crédit, actualise le rapprochement » ;
  - GuestFlow est injoignable, ou refuse la clé ou la signature : le zip est
    produit sans le relevé, et la cause est donnée (R2).
- Comme ce point remonte **avant** l'envoi à la comptable, Adrien rapproche
  dans GuestFlow, puis régénère le mois. Le zip déjà copié est remplacé selon
  la règle actuelle (question « remplacer ? »).

## Ce qu'on ne fait pas

- Rien n'est écrit dans GuestFlow ni dans Qonto : ni note, ni justificatif, ni
  rapprochement automatique déclenché par l'outil.
- On ne corrige pas ici le classement de la vente Martin dans l'export
  comptable de GuestFlow. C'est une session GuestFlow à part, avec son prompt
  du 10/12/2026.
- On ne traite pas ici l'écart entre les factures de séjour (location seule)
  et GuestFlow (location + taxe de séjour + prestations). Ce sera une spec à
  part.
- Pas de changement pour ADN-Dev et ADN-Group.
- Pas d'envoi du zip par mail à la comptable.
- Pas de nouvelle page ni de réglage dans l'interface : la configuration reste
  dans `confidential.json`.

## Risque

- **Le Pi de la maison est éteint ou injoignable** au moment de la
  génération : le relevé manque. La ligne passe en orange avec la cause, le
  reste du zip est produit (R2), et il suffit de régénérer plus tard.
- **Le rapprochement est en retard dans GuestFlow** : le relevé est juste mais
  incomplet. La section « À vérifier » et l'orange le rendent visible. Tant
  qu'Adrien ne rapproche pas, la comptable reçoit un relevé où ces crédits
  sont signalés comme non rapprochés, ce qui vaut toujours mieux que rien.
- **Le contrat entre deux dépôts.** Un champ renommé d'un côté casserait
  l'autre avec des tests verts des deux côtés. Pour l'éviter : un
  `version: 1` dans la réponse, refusé s'il est inconnu, et les vecteurs de
  signature et une réponse d'exemple figés à l'identique dans les deux dépôts.
- **Ordre de livraison.** GuestFlow d'abord (PR, puis release installée sur
  le Pi), l'outil Qonto ensuite. Tant que l'export n'existe pas, l'outil
  reçoit une 404 : il l'affiche en orange (« export absent : GuestFlow pas
  encore à jour »), sans bloquer.
- **Exposition de l'export sur Internet** (`guestflow.adn-dev.fr`). La clé
  plus la signature horodatée empêchent de forger un appel ou d'en rejouer un,
  et l'export est en lecture seule.

## Contrat v1 (figé, identique dans les deux dépôts)

**Appel.** `GET /connector/accounting/v1/receipts?month=AAAA-MM`, sans corps.
Il porte trois en-têtes :
- `Authorization: Bearer <ACCOUNTING_API_KEY>` ;
- `X-Accounting-Timestamp: <ms depuis epoch>` ;
- `X-Accounting-Signature: <hex>`.

La signature est `HMAC-SHA256(ACCOUNTING_SIGNING_SECRET, canon)`, où `canon` est
la `canonicalString` de `gate-access`, recopiée telle quelle :

```
GET\n<chemin avec la requête>\n<timestamp>\n<sha256 hex du corps, ici e3b0c442…b855>
```

L'horodatage est accepté à ± 2 minutes. Si la clé, le secret, l'horodatage ou
la signature manque ou ne correspond pas, la réponse est 401. Un `month` mal
formé, ou postérieur au mois en cours, donne 400.

**Vecteurs** (secret `test-accounting-secret`, timestamp `1796112000000`) :

| Chemin | Signature |
| --- | --- |
| `/connector/accounting/v1/receipts?month=2026-11` | `5350341440c810d8ef42d224b7d15207ba44dd92f114259fb0d2d725ac881579` |
| `/connector/accounting/v1/receipts?month=2026-12` | `c99706502b91a580b8bf605e2d05873439c6afed1956b468a47075104c2cdb1b` |

**Réponse 200.** La structure exacte est celle de `contrat-v1.json`.
- Les montants sont en centimes entiers, et les dates en ISO 8601 avec le
  décalage de Paris.
- `state` vaut `reconciled`, `partial`, `unmatched` ou `outside`.
- `kind` (affectation) vaut `stay` ou `standalone_sale`.
- `breakdown[].kind` vaut `lodging`, `tourist_tax`, `services` ou `commission`
  (négatif).
- Pour un crédit `reconciled`, la somme des `allocations[].amountCents` est
  égale au crédit ; pour un crédit `partial`, elle est inférieure.
- La somme des `breakdown` d'une affectation est égale à son montant, quand
  `breakdown` est présent (sinon `[]`).
- `paidLater[]` liste les ventes du mois encaissées après le mois.
  `settledAt` et `transactionId` y valent `null` tant que la vente n'est pas
  encaissée.
- `knownTransactionIds` liste tous les crédits du mois connus de GuestFlow,
  `outside` compris.
- L'outil refuse toute `version` différente de 1.

## Arbitrages (tranchés le 10/12/2026)

| # | Question | Décision |
| --- | --- | --- |
| R1 | Format dans le zip | PDF + CSV |
| R2 | GuestFlow injoignable | Orange, zip produit sans le relevé |
| R3 | Crédits non rapprochés à la génération | Orange, listés dans « À vérifier », zip produit |
| R4 | Mois d'un crédit | Date de versement Qonto en heure de Paris (celle du relevé bancaire) |
| R5 | Lots CB | Détail de chaque paiement du lot |
| R6 | Ventilation hébergement / taxe / prestations / commission | Affichée sous chaque affectation |

## Tests

**GuestFlow** (dans son dépôt, selon ses règles) :
- bornes du mois en heure de Paris : un versement le 01/12 à 06:00 UTC est en
  décembre, et un paiement le 30/11 à 23:30 Paris est en novembre ;
- crédit d'un lot CB avec deux paiements, crédit de plateforme groupé avec
  commission, crédit partiel, crédit `outside`, crédit non rapproché ;
- vente du mois encaissée le mois suivant (cas Martin), et vente pas encore
  encaissée ;
- signature valide, horodatage périmé, clé absente, secret non configuré :
  tout est refusé sauf le premier cas ;
- vecteurs figés.

**Outil Qonto** (pytest, sans réseau, export simulé) :
- signature conforme aux vecteurs figés ;
- PDF et CSV produits dans le dossier du mois, avant le zip. Le total du
  relevé est égal à la somme des crédits, et le CSV s'ouvre avec virgule
  décimale et accents intacts ;
- orange avec la cause exacte pour : un crédit non rapproché, un crédit absent
  de GuestFlow, un délai dépassé, 401/403, 404, `version` inconnue. Dans ces
  cas, le zip est quand même produit (R2/R3) ;
- société sans configuration `guestflow` : aucun appel ;
- « Joindre les justificatifs » : aucun appel ;
- la suite existante (001 à 009) reste verte.
- Contrôle visuel du PDF : un mois réel (novembre 2026) et un mois de
  50 crédits, avec des noms longs.
