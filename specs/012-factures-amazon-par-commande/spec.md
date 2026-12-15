# Spec 012 — Factures Amazon rapprochées par commande et par somme

Statut : **validée le 15/12/2026** (arbitrages F1 à F3). Pas de
changement d'écran (seuls les textes de cause des décisions changent) : résumé
dans le dialogue, pas de `resume.html`. Corrige les specs 001 (A5) et 005
(E-F1, E-F2).

## Constat

Relevé du 15/12/2026, récupération de décembre 2026 (ADN Dev). Toutes les
factures des commandes sont **bien téléchargées** : le défaut est dans le
rapprochement, qui fait confiance à la « référence de paiement » imprimée sur
les factures.

### C1 — Références de paiement croisées

Commande **406-3780809-0517145** : 3 débits Qonto et 3 factures.

| Débit Qonto | Réf. Qonto | Facture qui porte cette réf. | Facture au bon montant |
| --- | --- | --- | --- |
| 7,95 € | 3BV4DZJVDT6CGVF7 | FR64PHQ6CAEUD — 7,95 € | idem |
| 112,99 € | KMPL15NNBFN2PYCV | AT6005U5MKZ4DU — **15,90 €** | LU67J7QORAEUI (Amazon EU), **sans référence** |
| 15,90 € | 1UA2Z9PX9FZHB0E3 | **aucune** | AT6005U5MKZ4DU |

Résultat : 7,95 € joint ; 112,99 € → « facture partielle » (15,90 €) ;
15,90 € → « aucune facture ne porte la référence » (le repli E-F2 de la spec
005 ne regarde que les documents **sans** référence et ne voit donc pas
AT6005U5MKZ4DU).

### C2 — Facture de vendeur en anglais illisible

Commande **406-0856030-9081921** : 6 débits, 7 PDF. Le débit de **159,72 €**
(réf. 6ZCVKZ9AOMCN3IUI) n'a pas de justificatif. Les factures de cette réf.
font 22,97 + 97,49 = 120,46 €. Le PDF n° 4 (vendeur espagnol, « Invoice
Total 40,48 EUR ») n'est pas lu : l'intitulé anglais est inconnu. Même lu, le
compte ne tombe pas juste (120,46 + 40,48 = 160,94 € ≠ 159,72 €), et aucune
combinaison des factures de la commande ne fait 159,72 € : ce débit reste une
décision, mais elle doit montrer les documents et l'écart.

### Ce que la page Amazon permet de relier

La page de la commande liste les débits (date, montant), sans dire quelle
facture paie quel débit. Le lien fiable entre Amazon et Qonto est donc
**n° de commande + montants** : la référence de paiement n'est qu'un indice.

## Ce qu'on propose

### F-F1 — Rapprochement par commande et par somme exacte

Pour chaque commande, on télécharge **toutes** ses factures (inchangé) et on
réunit **tous les débits Qonto de la commande** traités dans l'exécution.
Une « facture » est un bloc de facture lisible (un PDF peut en contenir
plusieurs, une même facture listée deux fois ne compte qu'une fois — spec 005).

1. On cherche une **répartition** : chaque débit reçoit un groupe de factures
   dont la **somme est exactement** son montant ; une facture ne va qu'à un
   seul débit ; une facture déjà jointe dans l'exécution n'est pas réutilisée.
   Cas simple : un seul débit pour la commande et la somme de toutes les
   factures égale au débit → **toutes** les factures sont jointes.
2. **Une seule répartition possible** → jointe sans rien demander.
3. **Plusieurs** → on garde celles qui respectent le plus les références de
   paiement (facture portant la réf. du débit). Une seule reste → jointe.
   Sinon, un débit qui reçoit le même groupe dans toutes les répartitions
   restantes est joint ; les autres → décision.
4. **Aucune répartition complète** (un débit d'une autre période, une
   facture manquante…) → chaque débit est traité seul : un unique groupe au
   montant exact (départagé par la référence comme en 3) → joint ; sinon
   décision.
5. Remboursements : même règle entre avoirs et remboursements, jamais
   croisés avec les factures et débits.

La somme est **toujours** vérifiée : rien n'est joint automatiquement si le
total des factures jointes diffère du débit au centime près.

### F-F2 — Décision quand le compte ne tombe pas juste

La décision liste les factures de la commande non attribuées, avec leur
montant, et l'écart (« 3 factures : 22,97 € + 97,49 € + 40,48 € = 160,94 €
sur 159,72 € débités »). « Joindre quand même » joint ces factures.

### F-F3 — Formats de montant et canaux

- Totaux lus aussi sous « Invoice Total » et « Invoice amount » (vendeurs en
  anglais), et au format « EUR 69.90 » (devise devant, point décimal : factures
  d'abonnement Prime).
- Référence Qonto reconnue aussi avec le canal `AMZNBusiness`
  (« 406-0150793-5449153 AMZNBusiness 6H9QQUHEDVN3G76R »).

### F-F4 — Abonnements Prime

Relevé du 15/12/2026 : le débit Prime du 07/09/2026 (69,90 €, référence
« D01-6046630-7538252 Amazon Prime FR 5V16UH8IBF537R4I ») a été justifié à
la main. Sa facture est bien fournie par le menu « Facture » de la commande
D01-…, mais elle n'a **pas de référence de paiement** et son total
(« Total à payer EUR 69.90 ») n'était pas lu. Avec F-F1 et F-F3, elle est
rapprochée par n° de commande + montant exact et jointe sans question.

### F-F5 — Débits sans référence : recherche dans l'historique (F3)

Les débits « AMAZON PAYMENTS » (ou « Amazon Prime*… », « AMZN Mktp FR*… »)
sans n° de commande dans la référence Qonto. Relevé du 15/12/2026 : 9,59 €
débités le 02/10/2026 = commande 406-4246178-1414720 du 30/09 (total
9,59 €) ; 31,73 € débités le 03/10/2026 = commande 406-3495312-9359568 du
01/10 (31,73 €). Un seul compte Amazon pour les trois sociétés.

- L'historique des commandes (`/your-orders/orders?timeFilter=year-AAAA`) est
  lu **dans la page affichée** (son contenu est chiffré côté serveur et
  déchiffré par la page) : date, total, n° de chaque commande ; les commandes
  annulées (sans total) sont ignorées.
- Fenêtre : commandes passées de **30 jours avant à 2 jours après** la date du
  débit.
- Les commandes déjà rapprochées dans l'exécution par une référence Qonto sont
  écartées.
- **Une seule** commande de la fenêtre a exactement le montant du débit →
  ses factures sont téléchargées et jointes si leur somme est exactement le
  débit (F-F1, avec ce seul débit).
- Aucune ou plusieurs → décision, qui cite les commandes candidates (date,
  montant) quand il y en a plusieurs.
- Débits seulement : un remboursement sans référence reste une décision.

## Ce qu'on ne fait pas

- Jamais de rapprochement au montant seul hors de la commande : une facture
  d'une autre commande n'est jamais jointe.
- Pas de lecture de la page « Transactions » d'Amazon : elle ne relie pas
  débits et factures.
- Pas de découpage d'une commande sans référence en plusieurs débits
  (F-F5 ne cherche que des commandes dont le total est le débit).
- Pas de recherche au-delà de 16 factures dans une commande : au-delà, on
  garde la règle par référence (spec 005) et le reste en décision.

## Risques

- Deux répartitions au montant exact avec des références qui ne départagent
  pas → décision (jamais au hasard).
- Un PDF qui contient des factures de deux débits différents est joint aux
  deux débits (rare ; c'est déjà le cas aujourd'hui).
- Un débit de la commande payé dans une autre période peut « prendre » une
  facture dans une répartition : l'unicité exigée en 2–4 protège contre un
  mauvais ajout, au prix d'une décision de plus.

## Tests

- C1 (textes réels anonymisés) : 3 débits → 3 factures jointes, chacune à son
  montant, références croisées ignorées.
- 406-0856030-9081921 : les 5 débits justes restent joints comme aujourd'hui ;
  159,72 € → décision avec le détail et l'écart ; PDF n° 4 lu à 40,48 €.
- Un débit, trois factures dont la somme est égale → trois fichiers joints.
- Deux répartitions possibles départagées par la référence → jointes ; non
  départagées → décision.
- Prime : texte réel de la facture D01-6046630-7538252 → 69,90 € lu, jointe.
- F-F5 : faux historique — une commande au montant dans la fenêtre → jointe ;
  deux → décision citant les deux ; hors fenêtre → décision ; commande déjà
  prise par une référence → écartée ; remboursement → décision.
- Remboursement de 10,90 € (spec 005, avoir vendeur) : inchangé.
- Non-régression : toutes les commandes de novembre et décembre 2026.

## Arbitrages

- **F1** — Réf. de paiement incohérente mais une seule facture de la commande
  au montant exact (15/12/2026) : **jointe automatiquement**. Adrien précise :
  toutes les factures de la commande sont candidates, la somme jointe doit
  égaler le débit Qonto, solution valable pour tous les paiements Amazon.
- **F2** — Abonnements Prime (15/12/2026) : **à traiter** comme les
  commandes (F-F4).
- **F3** — Débits sans référence (15/12/2026) : **chercher par date et
  montant** dans l'historique des commandes (F-F5), unicité exigée.

## Précisions après relecture et rejeu sur données réelles (15/12/2026)

- **Débits déjà justifiés** : tous les débits Qonto connus de la commande
  (déjà justifiés, ou d'une autre période) entrent dans la répartition et
  gardent leur part des factures ; on ne leur joint rien. Une facture jointe
  lors d'une exécution précédente n'est jamais rejointe à un autre débit.
- **Trop de combinaisons** (garde-fou de la recherche) : règle par référence
  de paiement de la spec 005, jamais une décision « ambiguë » par défaut.
- **Historique (F-F5)** : une page n'est « vide » que si le compteur
  « N commandes passées » le confirme ; page non affichée (captcha, délai,
  autre adresse) → erreur signalée, aucune pièce jointe. Recherche réservée
  aux libellés Amazon de la boutique (« AMAZON PAYMENTS », « Amazon Prime »,
  « AMZN Mktp », « Amazon.fr », « AMZNBusiness », « AMAZON EU SARL ») sans
  n° de commande dans la référence ; jamais AWS.
- **Téléchargement** : Amazon répond parfois 503 quand les demandes
  s'enchaînent → jusqu'à 3 essais espacés.
- **Liens de facture S3** (`generated_invoices_v2/….pdf`) acceptés, en plus
  de `/documents/download/`. Certains vendeurs n'y mettent qu'un **reçu**
  (« n'a pas valeur de facture ») : son montant n'est pas lu, il reste une
  décision avec « Joindre quand même ».
- Intitulé anglais « Total payable » lu.

Rejeu du 15/12/2026 (ADN Dev septembre à décembre 2026, Solio janvier et
février 2026, sans rien joindre) : tout est joint automatiquement sauf
3 décisions justifiées — 159,72 € (écart de 1,22 €), 18,17 € (factures de
43,06 € : paiement mixte) et 9,59 € (reçu sans valeur de facture).
